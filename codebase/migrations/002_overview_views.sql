-- Read-only reporting views for the Overview control room.
-- Keeps all original source tables and source views unchanged.
create or replace view public.v_supplier_historical_reliability
with (security_invoker = true) as
select
    po.supplier_id,
    count(*)::integer as po_count,
    round(
        (100.0 * count(*) filter (where r.received_date <= po.promised_date) / nullif(count(*), 0))::numeric,
        2
    )::double precision as historical_otd_pct,
    round(
        (100.0 * sum(r.rejected_pieces) / nullif(sum(r.received_pieces), 0))::numeric,
        2
    )::double precision as historical_reject_pct
from public.historical_purchase_orders po
join public.historical_receipts r using (po_id)
group by po.supplier_id;

grant select on public.v_supplier_historical_reliability to service_role;
