-- Fix approve_plan RPC:
-- 1. Cast supplier_offers.valid_until (TEXT) to date when comparing to incidents.snapshot_date.
-- 2. Scope supplier-capacity check to committed reservations (excluding current plan)
--    plus the current plan's allocations instead of summing every historical draft.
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
                   and status in ('PROPOSED','VALIDATED')) then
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
      where plan_id=p_plan_id and version=p_plan_version and status in ('PROPOSED','VALIDATED');
    if p_decision='APPROVE' then
        insert into reservations(plan_id,offer_id,component_id,quantity_pieces)
        select plan_id,offer_id,component_id,quantity_pieces
        from plan_allocations where plan_id=p_plan_id
        on conflict (plan_id,offer_id,component_id) do nothing;
    end if;
    select jsonb_build_object('plan_id',p_plan_id,'decision',p_decision,'plan_version',p_plan_version) into result;
    return result;
end; $$;
