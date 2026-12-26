-- Commit-Time Revalidation Migration (007):
-- Closes 4 commit-time invariants inside approve_plan (Brief p. 6, 02_operating_rules.md):
-- 1. Live approval authority check against business_settings.extra_cost_authority_inr.
-- 2. Usable inventory drift check against plans.inventory_snapshot captured in persist_plan.
-- 3. Supplier capacity window coverage & 7-day staleness (as_of) check.
-- 4. MOQ & order_multiple_pieces recheck (with safe divide-by-zero guard).
--
-- Purely additive & backward-compatible: adds nullable plans.inventory_snapshot
-- and uses CREATE OR REPLACE FUNCTION keeping exact 6-arg signatures and
-- service_role-only EXECUTE permissions.

alter table public.plans add column if not exists inventory_snapshot jsonb;

create or replace function public.persist_plan(
    p_incident_id text, p_event_id text, p_snapshot_date date,
    p_plan jsonb, p_validation jsonb, p_actor_id text
) returns jsonb language plpgsql security definer set search_path = public as $$
declare allocation jsonb; message text; plan_status text; extra_cost numeric; plan_strategy text;
declare v_inventory_snapshot jsonb;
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

    select jsonb_object_agg(agg.pair_key, agg.usable_pieces)
      into v_inventory_snapshot
      from (
          select inv.plant_id || ':' || inv.component_id as pair_key,
                 sum(inv.on_hand_pieces - inv.reserved_elsewhere_pieces - inv.quarantine_pieces) as usable_pieces
            from inventory inv
           where (inv.plant_id, inv.component_id) in (
                 select distinct so.plant_id, so.component_id
                   from plan_allocations pa
                   join supplier_offers so on so.offer_id = pa.offer_id and so.component_id = pa.component_id
                  where pa.plan_id = p_plan->>'plan_id'
           )
           group by inv.plant_id, inv.component_id
      ) agg;

    if v_inventory_snapshot is not null then
        update plans set inventory_snapshot = v_inventory_snapshot
         where plan_id = p_plan->>'plan_id';
    end if;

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

create or replace function public.approve_plan(
    p_plan_id text,
    p_plan_version integer,
    p_actor_id text,
    p_decision text,
    p_idempotency_key text,
    p_allow_authority_override boolean default false
) returns jsonb language plpgsql security definer set search_path = public as $$
declare result jsonb;
declare existing_approval approvals%rowtype;
declare v_incident_id text;
declare v_extra_cost numeric;
declare v_inventory_snapshot jsonb;
declare v_snapshot_date date;
declare v_authority_limit numeric;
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

    -- Deterministic lock order: plan -> incident -> supplier_capacity -> inventory.
    select incident_id, extra_cost_inr, inventory_snapshot
      into v_incident_id, v_extra_cost, v_inventory_snapshot
      from plans where plan_id=p_plan_id for update;
    if v_incident_id is not null then
        select snapshot_date into v_snapshot_date from incidents where incident_id=v_incident_id for update;
    end if;
    perform 1 from supplier_capacity sc
     where sc.supplier_id in (select distinct pa.supplier_id from plan_allocations pa where pa.plan_id=p_plan_id)
     order by sc.supplier_id, sc.capacity_id
     for update;
    if p_decision='APPROVE' and v_inventory_snapshot is not null then
        perform 1 from inventory inv
         where (inv.plant_id || ':' || inv.component_id) in (select jsonb_object_keys(v_inventory_snapshot))
         order by inv.inventory_id
         for update;
    end if;

    if p_decision='APPROVE' then
      if not exists (select 1 from plans where plan_id=p_plan_id and version=p_plan_version
                   and status in ('PROPOSED','VALIDATED','PENDING_APPROVAL')) then
        raise exception 'stale or already committed plan version';
      end if;
      if exists (select 1 from plans where incident_id=v_incident_id
                   and plan_id<>p_plan_id and status='APPROVED') then
        raise exception 'incident already has an approved recovery plan';
      end if;
    end if;

    if p_decision='APPROVE' and exists (
        select 1 from plan_validations
        where plan_id=p_plan_id and passed=false
          and not (
              coalesce(p_allow_authority_override, false)
              and lower(message) like '%exceeds approver extra-cost authority%'
          )
    ) then
        raise exception 'plan has failed validation rules';
    end if;

    -- 1. Live approval authority check against business_settings.
    if p_decision='APPROVE' and not coalesce(p_allow_authority_override, false) then
        v_authority_limit := coalesce(
            (select numeric_value from business_settings where setting_key = 'extra_cost_authority_inr' limit 1),
            600000
        );
        if coalesce(v_extra_cost, 0) > v_authority_limit then
            raise exception 'candidate exceeds approver extra-cost authority';
        end if;
    end if;

    -- 2. Offer existence, active status, cap, MOQ, order multiple, validity & qualification.
    if p_decision='APPROVE' and exists (
        select 1 from plan_allocations pa
        left join supplier_offers so on so.offer_id=pa.offer_id and so.component_id=pa.component_id
        left join suppliers s on s.supplier_id=pa.supplier_id
        where pa.plan_id=p_plan_id
          and (so.offer_id is null or s.active<>1 or pa.quantity_pieces>so.offer_cap_pieces
               or pa.quantity_pieces < so.moq_pieces
               or so.order_multiple_pieces <= 0
               or mod(pa.quantity_pieces, so.order_multiple_pieces) <> 0
               or so.valid_until::date < v_snapshot_date
               or not exists (select 1 from qualifications q where q.supplier_id=so.supplier_id
                              and q.component_id=so.component_id and q.plant_id=so.plant_id
                              and q.status='APPROVED' and q.valid_from<=so.expected_arrival_date
                              and (q.valid_until is null or q.valid_until = '' or q.valid_until>=so.expected_arrival_date)))
    ) then
        raise exception 'plan facts changed or qualification is no longer valid';
    end if;

    -- 3a. Capacity evidence freshness (<= 7 days before incident snapshot_date).
    if p_decision='APPROVE' and v_snapshot_date is not null and exists (
        select 1 from plan_allocations pa
        join supplier_offers so on so.offer_id=pa.offer_id and so.component_id=pa.component_id
        join supplier_capacity sc on sc.supplier_id=pa.supplier_id
            and sc.window_start::date <= so.expected_arrival_date::date
            and sc.window_end::date >= so.expected_arrival_date::date
        where pa.plan_id=p_plan_id
          and (sc.as_of is null or sc.as_of = '' or (v_snapshot_date - left(sc.as_of, 10)::date) > 7)
    ) then
        raise exception 'supplier capacity evidence is stale and requires reconfirmation';
    end if;

    -- 3b. Capacity window coverage & deduplicated supplier-wide spare pool check.
    if p_decision='APPROVE' and exists (
        select 1 from plan_allocations pa
        join supplier_offers so on so.offer_id=pa.offer_id and so.component_id=pa.component_id
        where pa.plan_id=p_plan_id
          and not exists (
              select 1 from supplier_capacity sc
              where sc.supplier_id=pa.supplier_id
                and sc.window_start::date <= so.expected_arrival_date::date
                and sc.window_end::date >= so.expected_arrival_date::date
          )
    ) then
        raise exception 'current supplier capacity is insufficient';
    end if;

    if p_decision='APPROVE' and exists (
        select 1 from (
            select req.supplier_id,
                   req.quantity + coalesce(res.reserved_quantity, 0) as total_quantity,
                   cap.capacity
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
            left join (
                select covered.supplier_id, sum(covered.spare_pieces) as capacity
                from (
                    select distinct sc.supplier_id, sc.capacity_id, sc.spare_pieces
                    from plan_allocations pa
                    join supplier_offers so on so.offer_id = pa.offer_id and so.component_id = pa.component_id
                    join supplier_capacity sc on sc.supplier_id = pa.supplier_id
                        and sc.window_start::date <= so.expected_arrival_date::date
                        and sc.window_end::date >= so.expected_arrival_date::date
                    where pa.plan_id = p_plan_id
                ) covered
                group by covered.supplier_id
            ) cap on cap.supplier_id = req.supplier_id
        ) x where x.capacity is null or x.total_quantity > x.capacity
    ) then
        raise exception 'current supplier capacity is insufficient';
    end if;

    -- 4. Live usable inventory drift check against plan creation snapshot.
    if p_decision='APPROVE' and v_inventory_snapshot is not null and exists (
        select 1 from jsonb_each_text(v_inventory_snapshot) snap
        left join (
            select inv.plant_id || ':' || inv.component_id as pair_key,
                   sum(inv.on_hand_pieces - inv.reserved_elsewhere_pieces - inv.quarantine_pieces) as usable_pieces
            from inventory inv
            group by inv.plant_id, inv.component_id
        ) live on live.pair_key = snap.key
        where coalesce(live.usable_pieces, 0) < snap.value::integer
    ) then
        raise exception 'usable inventory changed since plan creation; replan required';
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

        update plans set status='SUPERSEDED'
          where incident_id=v_incident_id and plan_id<>p_plan_id and status='PENDING_APPROVAL';

        update incidents set status='PLAN_APPROVED'
          where incident_id=v_incident_id and status<>'RESOLVED';
    end if;

    select jsonb_build_object(
        'plan_id', p_plan_id,
        'decision', p_decision,
        'plan_version', p_plan_version,
        'authority_override', coalesce(p_allow_authority_override, false),
        'incident_status', case when p_decision='APPROVE' then 'PLAN_APPROVED' else null end
    ) into result;
    return result;
end; $$;

revoke all on function public.persist_plan(text, text, date, jsonb, jsonb, text) from public, anon, authenticated;
grant execute on function public.persist_plan(text, text, date, jsonb, jsonb, text) to service_role;

revoke all on function public.approve_plan(text, integer, text, text, text, boolean) from public, anon, authenticated;
grant execute on function public.approve_plan(text, integer, text, text, text, boolean) to service_role;
