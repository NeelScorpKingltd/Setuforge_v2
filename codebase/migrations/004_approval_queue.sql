-- Additive schema and RPC updates for the dedicated Approver Workbench
-- and Analyst "Submit for Approval" handoff.
alter table public.plans add column if not exists strategy text not null default 'COST';
alter table public.plans add column if not exists submitted_by text;
alter table public.plans add column if not exists submitted_by_email text;
alter table public.plans add column if not exists submitted_at timestamptz;
alter table public.plans add column if not exists submission_note text not null default '';
alter table public.plans add column if not exists decision_note text not null default '';

create index if not exists ix_plans_status_created on public.plans(status, created_at desc);

create or replace function persist_plan(
    p_incident_id text, p_event_id text, p_snapshot_date date,
    p_plan jsonb, p_validation jsonb, p_actor_id text
) returns jsonb language plpgsql security definer as $$
declare allocation jsonb; message text; plan_status text; extra_cost numeric; plan_strategy text;
begin
    insert into incidents(incident_id,event_id,snapshot_date)
    values (p_incident_id,p_event_id,p_snapshot_date)
    on conflict (incident_id) do update set event_id=excluded.event_id, snapshot_date=excluded.snapshot_date;

    plan_status := case when coalesce(p_validation->>'status','')='VALID' then 'VALIDATED' else 'PROPOSED' end;
    extra_cost := coalesce(
        (p_plan->>'cost_delta_inr')::numeric,
        (p_plan->>'extra_cost_inr')::numeric,
        (p_validation->'calculations'->>'extra_cost_inr')::numeric,
        0
    );
    plan_strategy := coalesce(nullif(p_plan->>'strategy',''), 'COST');

    insert into plans(plan_id,incident_id,version,status,candidate_cost_inr,extra_cost_inr,strategy,created_by)
    values (p_plan->>'plan_id',p_incident_id,coalesce((p_plan->>'version')::integer,1),plan_status,
            coalesce((p_plan->>'candidate_cost_inr')::numeric,0),extra_cost,plan_strategy,p_actor_id)
    on conflict (plan_id) do update set status=excluded.status,
        candidate_cost_inr=excluded.candidate_cost_inr,
        extra_cost_inr=excluded.extra_cost_inr,
        strategy=excluded.strategy;

    for allocation in select * from jsonb_array_elements(coalesce(p_plan->'allocations','[]'::jsonb)) loop
        insert into plan_allocations(plan_id,offer_id,component_id,supplier_id,quantity_pieces)
        values (p_plan->>'plan_id',allocation->>'offer_id',allocation->>'component_id',
                allocation->>'supplier_id',(allocation->>'quantity_pieces')::integer)
        on conflict (plan_id,offer_id,component_id) do update set quantity_pieces=excluded.quantity_pieces;
    end loop;

    for message in select value from jsonb_array_elements_text(coalesce(p_validation->'errors','[]'::jsonb)) loop
        insert into plan_validations(plan_id,rule_code,passed,message)
        values (p_plan->>'plan_id','VALIDATION',false,message);
    end loop;
    for message in select value from jsonb_array_elements_text(coalesce(p_validation->'warnings','[]'::jsonb)) loop
        insert into plan_validations(plan_id,rule_code,passed,message)
        values (p_plan->>'plan_id','VALIDATION_WARNING',true,message);
    end loop;
    return jsonb_build_object('incident_id',p_incident_id,'plan_id',p_plan->>'plan_id',
                              'version',coalesce((p_plan->>'version')::integer,1),'status',plan_status);
end; $$;

create or replace function approve_plan(
    p_plan_id text, p_plan_version integer, p_actor_id text,
    p_decision text, p_idempotency_key text
) returns jsonb language plpgsql security definer as $$
declare result jsonb;
declare existing_approval approvals%rowtype;
begin
    if p_decision not in ('APPROVE','REJECT') then raise exception 'invalid decision'; end if;
    select * into existing_approval from approvals where idempotency_key=p_idempotency_key;
    if found then
        if existing_approval.plan_id<>p_plan_id or existing_approval.plan_version<>p_plan_version
           or existing_approval.decision<>p_decision then
            raise exception 'idempotency key already belongs to another decision';
        end if;
        return jsonb_build_object('plan_id',p_plan_id,'decision',existing_approval.decision,
                                  'plan_version',existing_approval.plan_version,'replayed',true);
    end if;
    if p_decision='APPROVE' then
      if not exists (select 1 from plans where plan_id=p_plan_id and version=p_plan_version
                   and status in ('PROPOSED','VALIDATED','PENDING_APPROVAL')) then
        raise exception 'stale or already committed plan version';
      end if;
    end if;
    if p_decision='APPROVE' and exists (select 1 from plan_validations where plan_id=p_plan_id and passed=false) then
        raise exception 'plan has failed validation rules';
    end if;
    if p_decision='APPROVE' and exists (
        select 1 from plan_allocations pa
        left join supplier_offers so on so.offer_id=pa.offer_id and so.component_id=pa.component_id
        left join suppliers s on s.supplier_id=pa.supplier_id
        where pa.plan_id=p_plan_id
          and (so.offer_id is null or s.active<>1 or pa.quantity_pieces>so.offer_cap_pieces
               or so.valid_until::date < (select i.snapshot_date from incidents i join plans p on p.incident_id=i.incident_id where p.plan_id=p_plan_id)
               or not exists (select 1 from qualifications q where q.supplier_id=so.supplier_id
                              and q.component_id=so.component_id and q.plant_id=so.plant_id
                              and q.status='APPROVED' and q.valid_from<=so.expected_arrival_date
                              and (q.valid_until is null or q.valid_until>=so.expected_arrival_date)))
    ) then
        raise exception 'plan facts changed or qualification is no longer valid';
    end if;
    if p_decision='APPROVE' and exists (
        select 1 from (
            select req.supplier_id,
                   req.quantity + coalesce(res.reserved_quantity, 0) as total_quantity,
                   max(sc.spare_pieces) as capacity
            from (
                select pa.supplier_id, sum(pa.quantity_pieces) as quantity
                from plan_allocations pa
                where pa.plan_id = p_plan_id
                group by pa.supplier_id
            ) req
            left join (
                select so.supplier_id, sum(r.quantity_pieces) as reserved_quantity
                from reservations r
                join supplier_offers so on so.offer_id = r.offer_id and so.component_id = r.component_id
                where r.plan_id <> p_plan_id
                group by so.supplier_id
            ) res on res.supplier_id = req.supplier_id
            left join supplier_capacity sc on sc.supplier_id = req.supplier_id
            group by req.supplier_id, req.quantity, res.reserved_quantity
        ) x where x.capacity is null or x.total_quantity > x.capacity
    ) then
        raise exception 'current supplier capacity is insufficient';
    end if;
    if p_decision='REJECT' and not exists (select 1 from plans where plan_id=p_plan_id and version=p_plan_version) then
        raise exception 'unknown plan version';
    end if;
    insert into approvals(plan_id,plan_version,actor_id,decision,idempotency_key)
    values (p_plan_id,p_plan_version,p_actor_id,p_decision,p_idempotency_key)
    on conflict (idempotency_key) do nothing;
    update plans set status=case when p_decision='APPROVE' then 'APPROVED' else 'REJECTED' end
      where plan_id=p_plan_id and version=p_plan_version and status in ('PROPOSED','VALIDATED','PENDING_APPROVAL');
    if p_decision='APPROVE' then
        insert into reservations(plan_id,offer_id,component_id,quantity_pieces)
        select plan_id,offer_id,component_id,quantity_pieces
        from plan_allocations where plan_id=p_plan_id
        on conflict (plan_id,offer_id,component_id) do nothing;
    end if;
    select jsonb_build_object('plan_id',p_plan_id,'decision',p_decision,'plan_version',p_plan_version) into result;
    return result;
end; $$;
