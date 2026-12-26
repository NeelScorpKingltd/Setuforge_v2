"""Read-only, enriched operational explorer payload for the Live Data screen."""

from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Any

from .config import Settings
from .repositories import SupabaseRepository
from .rules import effective_tariff_rate, resolve_fx_rate

logger = logging.getLogger(__name__)


def _safe_select(repository: SupabaseRepository, table: str) -> list[dict[str, Any]]:
    """Read optional or runtime tables without failing the whole explorer."""

    if getattr(repository, "client", None) is None:
        return []
    try:
        return repository.select(table)
    except Exception:
        logger.warning("live_data_table_skipped table=%s", table)
        return []


def _parse_deadline(due_date: Any, production_days: int) -> str:
    raw = str(due_date or "")[:10]
    if not raw:
        return ""
    try:
        return (date.fromisoformat(raw) - timedelta(days=int(production_days or 0))).isoformat()
    except ValueError:
        return raw


def build_live_data_payload(repository: SupabaseRepository, settings: Settings) -> dict[str, Any]:
    """Assemble full, enriched read-only operational datasets across all 3 plants."""

    plants_rows = _safe_select(repository, "plants")
    comps_rows = _safe_select(repository, "components")
    suppliers_rows = _safe_select(repository, "suppliers")
    customers_rows = _safe_select(repository, "customers")
    orders_rows = _safe_select(repository, "sales_orders")
    lines_rows = _safe_select(repository, "sales_order_lines")
    inv_rows = _safe_select(repository, "inventory")
    offers_rows = _safe_select(repository, "supplier_offers")
    inbound_rows = _safe_select(repository, "inbound_shipments")
    disruptions_rows = _safe_select(repository, "disruptions")
    tariffs_rows = _safe_select(repository, "tariff_policies")
    fx_rows = _safe_select(repository, "fx_rates")
    cap_rows = _safe_select(repository, "supplier_capacity")
    qual_rows = _safe_select(repository, "qualifications")
    rel_rows = _safe_select(repository, "v_supplier_historical_reliability")
    plans_rows = _safe_select(repository, "plans")
    res_rows = _safe_select(repository, "reservations")

    try:
        incident_statuses = repository.incident_statuses() if getattr(repository, "client", None) is not None else {}
    except Exception:
        incident_statuses = {}

    plants_map = {r["plant_id"]: r for r in plants_rows if r.get("plant_id")}
    comps_map = {r["component_id"]: r for r in comps_rows if r.get("component_id")}
    suppliers_map = {r["supplier_id"]: r for r in suppliers_rows if r.get("supplier_id")}
    customers_map = {r["customer_id"]: r for r in customers_rows if r.get("customer_id")}
    offers_map = {r["offer_id"]: r for r in offers_rows if r.get("offer_id")}
    plans_map = {r["plan_id"]: r for r in plans_rows if r.get("plan_id")}
    rel_map = {r["supplier_id"]: r for r in rel_rows if r.get("supplier_id")}
    snapshot_date = settings.business_snapshot_date

    # 1. Open orders with deduplicated revenue from sales_order_lines (never BOM join).
    revenue_by_order: dict[str, float] = {}
    for line in lines_rows:
        oid = str(line.get("order_id") or "")
        qty = int(line.get("quantity") or 0)
        price = float(line.get("unit_revenue_inr") or 0.0)
        revenue_by_order[oid] = revenue_by_order.get(oid, 0.0) + qty * price

    open_orders: list[dict[str, Any]] = []
    critical_orders_count = 0
    for order in orders_rows:
        if str(order.get("status") or "").upper() != "OPEN":
            continue
        oid = str(order.get("order_id") or "")
        cid = str(order.get("customer_id") or "")
        pid = str(order.get("plant_id") or "")
        cust = customers_map.get(cid, {})
        plant = plants_map.get(pid, {})
        priority = str(cust.get("priority") or "NORMAL").upper()
        if priority == "CRITICAL":
            critical_orders_count += 1
        due = str(order.get("due_date") or "")[:10]
        open_orders.append({
            "order_id": oid,
            "customer_id": cid,
            "customer_name": cust.get("name", cid),
            "priority": priority,
            "plant_id": pid,
            "plant_name": plant.get("name", pid),
            "due_date": due,
            "production_deadline": _parse_deadline(due, int(plant.get("production_days") or 0)),
            "order_revenue_inr": round(revenue_by_order.get(oid, 0.0), 0),
            "status": str(order.get("status") or "OPEN").upper(),
        })
    open_orders.sort(key=lambda r: (r["production_deadline"] or "9999-12-31", r["order_id"]))

    # 2. Inventory with computed usable stock.
    inventory: list[dict[str, Any]] = []
    total_usable = 0
    for row in inv_rows:
        pid = str(row.get("plant_id") or "")
        cid = str(row.get("component_id") or "")
        on_hand = int(row.get("on_hand_pieces") or 0)
        reserved = int(row.get("reserved_elsewhere_pieces") or 0)
        quarantine = int(row.get("quarantine_pieces") or 0)
        usable = on_hand - reserved - quarantine
        total_usable += usable
        inventory.append({
            "plant_id": pid,
            "plant_name": plants_map.get(pid, {}).get("name", pid),
            "component_id": cid,
            "component_name": comps_map.get(cid, {}).get("name", cid),
            "on_hand_pieces": on_hand,
            "reserved_elsewhere_pieces": reserved,
            "quarantine_pieces": quarantine,
            "usable_pieces": usable,
            "as_of": str(row.get("as_of") or "")[:10],
        })
    inventory.sort(key=lambda r: (r["plant_id"], r["component_id"]))

    # Active tariff policy lookup (prefer first positive-rate disruption policy).
    active_policy_ids = {
        str(d.get("policy_id") or "") for d in disruptions_rows if d.get("policy_id")
    }

    # 3. Supplier offers with import_date-gated tariff and landed INR/pc.
    supplier_offers: list[dict[str, Any]] = []
    for offer in offers_rows:
        sid = str(offer.get("supplier_id") or "")
        cid = str(offer.get("component_id") or "")
        pid = str(offer.get("plant_id") or "")
        sup = suppliers_map.get(sid, {})
        comp = comps_map.get(cid, {})
        plant = plants_map.get(pid, {})
        currency = str(offer.get("currency") or "INR")
        fx = resolve_fx_rate(currency, fx_rows, snapshot_date)
        freight = float(offer.get("freight_per_piece_inr") or 0.0)
        origin = str(sup.get("country_code") or "")
        hs = str(comp.get("hs_code") or "")
        policy = next(
            (
                t
                for t in tariffs_rows
                if (not active_policy_ids or t.get("policy_id") in active_policy_ids)
                and float(t.get("rate") or 0) > 0
                and t.get("origin_country") == origin
                and t.get("hs_code") == hs
            ),
            None,
        )
        import_date = str(offer.get("import_date") or offer.get("expected_arrival_date") or "")[:10]
        applied_rate = effective_tariff_rate(import_date, policy)
        if applied_rate > 0:
            tariff_label = f"+{round(applied_rate * 100)}%"
        elif policy and float(policy.get("rate") or 0) > 0:
            tariff_label = "Pre-tariff"
        else:
            tariff_label = "Tariff-free"
        if fx is None:
            base_out = None
            landed_out = None
        else:
            pieces = max(int(offer.get("pieces_per_quote_unit") or 1), 1)
            base = float(offer.get("price_per_quote_unit") or 0.0) / pieces * fx
            base_out = round(base, 2)
            landed_out = round(base + freight + (base * applied_rate), 2)
        supplier_offers.append({
            "offer_id": str(offer.get("offer_id") or ""),
            "supplier_id": sid,
            "supplier_name": sup.get("name", sid),
            "country_code": origin,
            "component_id": cid,
            "component_name": comp.get("name", cid),
            "plant_id": pid,
            "plant_name": plant.get("name", pid),
            "mode": str(offer.get("mode") or "REGULAR").upper(),
            "currency": currency,
            "base_price_inr": base_out,
            "freight_per_piece_inr": round(freight, 2),
            "applied_tariff_pct": round(applied_rate * 100, 1),
            "tariff_label": tariff_label,
            "landed_cost_inr": landed_out,
            "fx_missing": fx is None,
            "moq_pieces": int(offer.get("moq_pieces") or 0),
            "offer_cap_pieces": int(offer.get("offer_cap_pieces") or 0),
            "import_date": import_date,
            "expected_arrival_date": str(offer.get("expected_arrival_date") or "")[:10],
        })
    supplier_offers.sort(
        key=lambda r: (
            r["component_id"],
            float("inf") if r["landed_cost_inr"] is None else r["landed_cost_inr"],
            r["offer_id"],
        )
    )

    # 4. Inbound shipments with clean dates.
    inbound_shipments: list[dict[str, Any]] = []
    inb_confirmed = 0
    inb_pending = 0
    inb_cancelled = 0
    for row in inbound_rows:
        sid = str(row.get("supplier_id") or "")
        cid = str(row.get("component_id") or "")
        pid = str(row.get("plant_id") or "")
        st = str(row.get("status") or "UNKNOWN").upper()
        if st == "CONFIRMED":
            inb_confirmed += 1
        elif st == "PENDING":
            inb_pending += 1
        elif st == "CANCELLED":
            inb_cancelled += 1
        inbound_shipments.append({
            "inbound_id": str(row.get("inbound_id") or ""),
            "supplier_id": sid,
            "supplier_name": suppliers_map.get(sid, {}).get("name", sid),
            "component_id": cid,
            "component_name": comps_map.get(cid, {}).get("name", cid),
            "plant_id": pid,
            "plant_name": plants_map.get(pid, {}).get("name", pid),
            "quantity_pieces": int(row.get("quantity_pieces") or 0),
            "expected_arrival_date": str(row.get("expected_arrival_date") or "")[:10],
            "import_date": str(row.get("import_date") or "")[:10],
            "status": st,
            "updated_at": str(row.get("updated_at") or "")[:10],
        })
    inbound_shipments.sort(key=lambda r: (r["expected_arrival_date"] or "9999-12-31", r["inbound_id"]))

    # 5. Committed reservations enriched with supplier/component/plant/incident.
    reserved_by_supplier: dict[str, int] = {}
    reservations: list[dict[str, Any]] = []
    total_reserved_pcs = 0
    for row in res_rows:
        oid = str(row.get("offer_id") or "")
        pid_plan = str(row.get("plan_id") or "")
        offer = offers_map.get(oid, {})
        sid = str(offer.get("supplier_id") or "")
        cid = str(row.get("component_id") or offer.get("component_id") or "")
        plant_id = str(offer.get("plant_id") or "")
        qty = int(row.get("quantity_pieces") or 0)
        total_reserved_pcs += qty
        if sid:
            reserved_by_supplier[sid] = reserved_by_supplier.get(sid, 0) + qty
        plan = plans_map.get(pid_plan, {})
        reservations.append({
            "plan_id": pid_plan,
            "incident_id": str(plan.get("incident_id") or ""),
            "plan_status": str(plan.get("status") or "APPROVED").upper(),
            "offer_id": oid,
            "supplier_id": sid,
            "supplier_name": suppliers_map.get(sid, {}).get("name", sid),
            "component_id": cid,
            "component_name": comps_map.get(cid, {}).get("name", cid),
            "plant_id": plant_id,
            "quantity_pieces": qty,
        })
    reservations.sort(key=lambda r: (r["plan_id"], r["component_id"], r["offer_id"]))

    # 6. Suppliers & shared spare capacity vs. committed reservations.
    spare_by_supplier: dict[str, int] = {}
    for c in cap_rows:
        sid = str(c.get("supplier_id") or "")
        spare_by_supplier[sid] = max(spare_by_supplier.get(sid, 0), int(c.get("spare_pieces") or 0))
    quals_by_supplier: dict[str, int] = {}
    for q in qual_rows:
        if str(q.get("status") or "").upper() == "APPROVED":
            sid = str(q.get("supplier_id") or "")
            quals_by_supplier[sid] = quals_by_supplier.get(sid, 0) + 1

    suppliers_capacity: list[dict[str, Any]] = []
    for sup in suppliers_rows:
        sid = str(sup.get("supplier_id") or "")
        spare = spare_by_supplier.get(sid, 0)
        res_qty = reserved_by_supplier.get(sid, 0)
        stated = round(float(sup.get("on_time_rate") or 0.0) * 100, 1)
        rel = rel_map.get(sid, {})
        hist = round(float(rel["historical_otd_pct"]), 1) if rel.get("historical_otd_pct") is not None else None
        suppliers_capacity.append({
            "supplier_id": sid,
            "name": sup.get("name", sid),
            "country_code": str(sup.get("country_code") or ""),
            "active": bool(int(sup.get("active") or 0) == 1),
            "spare_pieces": spare,
            "reserved_pieces": res_qty,
            "remaining_capacity": max(spare - res_qty, 0),
            "stated_otd_pct": stated,
            "historical_otd_pct": hist,
            "otd_gap_warning": hist is not None and (stated - hist) >= 15.0,
            "quality_pass_rate_pct": round(float(sup.get("quality_pass_rate") or 0.0) * 100, 1),
            "approved_qualifications": quals_by_supplier.get(sid, 0),
        })
    suppliers_capacity.sort(key=lambda r: r["supplier_id"])

    # 7. Disruptions enriched with incident lifecycle status and approved plan.
    approved_by_incident: dict[str, str] = {}
    for p in plans_rows:
        if str(p.get("status") or "").upper() == "APPROVED":
            iid = str(p.get("incident_id") or "")
            if iid:
                approved_by_incident[iid] = str(p.get("plan_id") or "")

    disruptions: list[dict[str, Any]] = []
    for row in disruptions_rows:
        eid = str(row.get("event_id") or "")
        raw_status = str(incident_statuses.get(eid, {}).get("status") or "OPEN").upper()
        if raw_status != "RESOLVED" and eid in approved_by_incident:
            raw_status = "PLAN_APPROVED"
        disruptions.append({
            "event_id": eid,
            "title": str(row.get("title") or eid),
            "event_type": str(row.get("event_type") or "UNKNOWN"),
            "effective_from": str(row.get("effective_from") or "")[:10],
            "policy_id": str(row.get("policy_id") or ""),
            "status": raw_status,
            "approved_plan_id": approved_by_incident.get(eid, ""),
        })
    disruptions.sort(key=lambda r: r["event_id"])

    return {
        "snapshot_date": settings.business_snapshot_date,
        "summary": {
            "open_orders_count": len(open_orders),
            "critical_orders_count": critical_orders_count,
            "inventory_rows_count": len(inventory),
            "total_usable_pieces": total_usable,
            "supplier_offers_count": len(supplier_offers),
            "suppliers_count": len(suppliers_capacity),
            "inbound_count": len(inbound_shipments),
            "inbound_confirmed_count": inb_confirmed,
            "inbound_pending_count": inb_pending,
            "inbound_cancelled_count": inb_cancelled,
            "reservations_count": len(reservations),
            "reserved_pieces": total_reserved_pcs,
            "disruptions_count": len(disruptions),
        },
        "open_orders": open_orders,
        "inventory": inventory,
        "supplier_offers": supplier_offers,
        "inbound_shipments": inbound_shipments,
        "suppliers_capacity": suppliers_capacity,
        "reservations": reservations,
        "disruptions": disruptions,
    }
