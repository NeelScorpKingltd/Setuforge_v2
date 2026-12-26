-- Pilot Hardening Migration (006):
-- 1. Row-level locking (SELECT ... FOR UPDATE) in approve_plan to prevent
--    concurrent cross-incident capacity & double-approval race conditions.
-- 2. Multi-tier executive override parameter (p_allow_authority_override) that
--    permits ADMIN-only override strictly when the ONLY failed rule is extra-cost
--    authority (all other hard rules remain non-overridable).
-- 3. Supabase security hardening:
--    - Enable RLS on all public tables (default-deny for anon/authenticated;
--      FastAPI backend uses service_role).
--    - Switch all public reporting views to security_invoker = true.
--    - Pin search_path = public on persist_plan and approve_plan.
--    - Revoke EXECUTE on SECURITY DEFINER RPCs from PUBLIC/anon/authenticated
--      and grant strictly to service_role.

drop function if exists public.approve_plan(text, integer, text, text, text);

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

    -- Deterministic lock order: plan -> incident -> supplier_capacity rows.
    select incident_id into v_incident_id from plans where plan_id=p_plan_id for update;
    if v_incident_id is not null then
        perform 1 from incidents where incident_id=v_incident_id for update;
    end if;
    perform 1 from supplier_capacity sc
     where sc.supplier_id in (select distinct pa.supplier_id from plan_allocations pa where pa.plan_id=p_plan_id)
     order by sc.supplier_id, sc.capacity_id
     for update;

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

alter function public.persist_plan(text, text, date, jsonb, jsonb, text) set search_path = public;

revoke all on function public.persist_plan(text, text, date, jsonb, jsonb, text) from public, anon, authenticated;
grant execute on function public.persist_plan(text, text, date, jsonb, jsonb, text) to service_role;

revoke all on function public.approve_plan(text, integer, text, text, text, boolean) from public, anon, authenticated;
grant execute on function public.approve_plan(text, integer, text, text, text, boolean) to service_role;

alter view public.v_available_inventory set (security_invoker = true);
alter view public.v_open_component_demand set (security_invoker = true);
alter view public.v_supplier_historical_reliability set (security_invoker = true);

do $$
declare r record;
begin
    for r in select tablename from pg_tables where schemaname = 'public' loop
        execute format('alter table public.%I enable row level security;', r.tablename);
    end loop;
end $$;
