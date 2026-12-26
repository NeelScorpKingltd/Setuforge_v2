"""Deterministic read-only hydrator for the multi-incident Approver Workbench."""

from __future__ import annotations

from datetime import date
from typing import Any

from .config import Settings
from .impact import ImpactCalculator
from .repositories import SupabaseOperationsRepository, SupabaseRepository
from .rules import effective_tariff_rate, pre_disruption_baseline_cost, resolve_fx_rate


def _safe_select(repository: SupabaseRepository, table: str, columns: str = "*") -> list[dict[str, Any]]:
    """Read optional tables or reporting views without failing the approval queue."""

    try:
        return repository.select(table, columns)
    except Exception:
        return []


def _parse_iso(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _compute_incident_impact_map(
    incident_ids: set[str],
    repository: SupabaseRepository,
    operations_repository: SupabaseOperationsRepository,
) -> dict[str, dict[str, Any]]:
    """Compute real, deduplicated revenue/shortfall/cutoff facts once per incident."""

    disruptions = {row.get("event_id"): row for row in _safe_select(repository, "disruptions")}
    orders = {row.get("order_id"): row for row in _safe_select(repository, "sales_orders")}
    customers = {row.get("customer_id"): row for row in _safe_select(repository, "customers")}
    products = {row.get("product_id"): row for row in _safe_select(repository, "products")}
    plants = {row.get("plant_id"): row for row in _safe_select(repository, "plants")}
    lines_by_order: dict[str, list[dict[str, Any]]] = {}
    for line in _safe_select(repository, "sales_order_lines"):
        lines_by_order.setdefault(line["order_id"], []).append(line)

    calc = ImpactCalculator(operations_repository)
    result: dict[str, dict[str, Any]] = {}
    for inc_id in sorted(incident_ids):
        dis = disruptions.get(inc_id, {})
        try:
            impact = calc.calculate(inc_id)
        except Exception:
            result[inc_id] = {
                "incident_id": inc_id,
                "title": dis.get("title", inc_id),
                "event_type": dis.get("event_type", "UNKNOWN"),
                "effective_from": str(dis.get("effective_from") or "")[:10],
                "revenue_protected_inr": 0.0,
                "margin_protected_inr": 0.0,
                "affected_orders": 0,
                "critical_orders": 0,
                "shortfall_pieces": 0,
                "shortfall": {},
                "plants": [],
                "earliest_cutoff": None,
                "earliest_cutoff_plant": "",
                "order_details": [],
                "production_deadlines": {},
            }
            continue

        rev = 0.0
        margin = 0.0
        crit = 0
        plant_ids: set[str] = set()
        for oid in impact.affected_orders:
            order = orders.get(oid, {})
            if order.get("plant_id"):
                plant_ids.add(order["plant_id"])
            if customers.get(order.get("customer_id"), {}).get("priority") == "CRITICAL":
                crit += 1
            for line in lines_by_order.get(oid, []):
                line_rev = int(line.get("quantity") or 0) * float(line.get("unit_revenue_inr") or 0)
                margin_rate = float(products.get(line.get("product_id"), {}).get("contribution_margin_rate") or 0)
                rev += line_rev
                margin += line_rev * margin_rate

        earliest_cutoff = min(impact.production_deadlines.values()) if impact.production_deadlines else None
        cutoff_plant = ""
        if earliest_cutoff:
            for oid, dd in impact.production_deadlines.items():
                if dd == earliest_cutoff:
                    cutoff_plant = orders.get(oid, {}).get("plant_id", "")
                    break

        plant_labels = [
            f"{pid} {plants.get(pid, {}).get('city', '')}".strip() for pid in sorted(plant_ids)
        ]
        result[inc_id] = {
            "incident_id": inc_id,
            "title": dis.get("title", inc_id),
            "event_type": dis.get("event_type", "UNKNOWN"),
            "effective_from": str(dis.get("effective_from") or "")[:10],
            "revenue_protected_inr": round(rev, 0),
            "margin_protected_inr": round(margin, 0),
            "affected_orders": len(impact.affected_orders),
            "critical_orders": crit,
            "shortfall_pieces": sum(max(int(v), 0) for v in impact.shortfall.values()),
            "shortfall": impact.shortfall,
            "plants": sorted(plant_ids),
            "plant_labels": plant_labels,
            "earliest_cutoff": earliest_cutoff,
            "earliest_cutoff_plant": cutoff_plant,
            "order_details": impact.order_details,
            "production_deadlines": impact.production_deadlines,
        }
    return result


def build_approval_queue(
    repository: SupabaseRepository,
    operations_repository: SupabaseOperationsRepository,
    settings: Settings,
) -> dict[str, Any]:
    """Assemble cross-incident approval items hydrated with live impact and guardrails."""

    plans = repository.list_all_plans_with_details(limit=60)
    try:
        authority_limit = float(repository.approval_authority(settings.extra_cost_authority_inr))
    except Exception:
        authority_limit = float(settings.extra_cost_authority_inr)

    suppliers_map = {row["supplier_id"]: row for row in _safe_select(repository, "suppliers")}
    offer_rows_raw = _safe_select(repository, "supplier_offers")
    offers_map = {row["offer_id"]: row for row in offer_rows_raw}
    fx_rows = _safe_select(repository, "fx_rates")
    offer_rows_with_fx = [
        {**row, "fx_rate": resolve_fx_rate(row.get("currency"), fx_rows, settings.business_snapshot_date)}
        for row in offer_rows_raw
    ]
    tariffs = _safe_select(repository, "tariff_policies")
    components_map = {row["component_id"]: row for row in _safe_select(repository, "components")}
    rel_map = {row["supplier_id"]: row for row in _safe_select(repository, "v_supplier_historical_reliability")}

    incident_ids = {str(plan.get("incident_id") or "") for plan in plans if plan.get("incident_id")}
    impact_map = _compute_incident_impact_map(incident_ids, repository, operations_repository)

    items: list[dict[str, Any]] = []
    for plan in plans:
        inc_id = str(plan.get("incident_id") or "")
        imp = impact_map.get(inc_id, {})
        enriched_allocs: list[dict[str, Any]] = []
        pre_event_total = 0.0
        recomputed_total = 0.0
        latest_eta: str | None = None
        all_active = True
        otd_warnings: list[str] = []
        seen_warn: set[str] = set()

        for alloc in plan.get("allocations", []):
            oid = alloc.get("offer_id", "")
            offer = offers_map.get(oid, {})
            sid = alloc.get("supplier_id", "")
            sup = suppliers_map.get(sid, {})
            cid = alloc.get("component_id", "")
            hs = str(components_map.get(cid, {}).get("hs_code") or "")
            qty = int(alloc.get("quantity_pieces") or 0)
            if sup and int(sup.get("active") or 0) != 1:
                all_active = False

            currency = offer.get("currency", "INR")
            fx = resolve_fx_rate(currency, fx_rows, settings.business_snapshot_date)
            origin = str(sup.get("country_code") or "")
            policy = next(
                (t for t in tariffs if float(t.get("rate") or 0) > 0 and t.get("origin_country") == origin and t.get("hs_code") == hs),
                None,
            )
            import_date = str(offer.get("import_date") or offer.get("expected_arrival_date") or "")[:10]
            applied_tariff = effective_tariff_rate(import_date, policy)
            if fx is None:
                unit_cost = None
                est_cost = None
            else:
                pieces_per_unit = max(int(offer.get("pieces_per_quote_unit") or 1), 1)
                base = float(offer.get("price_per_quote_unit") or 0) / pieces_per_unit * fx
                freight = float(offer.get("freight_per_piece_inr") or 0)
                unit_cost = base + freight + (base * applied_tariff)
                est_cost = unit_cost * qty
                recomputed_total += est_cost

            eta = str(offer.get("expected_arrival_date") or "")[:10]
            if eta and (latest_eta is None or eta > latest_eta):
                latest_eta = eta

            stated_otd = round(float(sup.get("on_time_rate") or 0) * 100, 1)
            rel = rel_map.get(sid)
            hist_otd = round(float(rel["historical_otd_pct"]), 1) if rel and rel.get("historical_otd_pct") is not None else None
            if hist_otd is not None and (stated_otd - hist_otd) >= 15.0 and sid not in seen_warn:
                seen_warn.add(sid)
                otd_warnings.append(f"{sid} ({hist_otd}%)")

            enriched_allocs.append({
                **alloc,
                "plant_id": offer.get("plant_id", (imp.get("plants") or ["PL01"])[0]),
                "mode": offer.get("mode", "REGULAR"),
                "expected_arrival_date": eta,
                "import_date": import_date,
                "tariff_rate": applied_tariff,
                "unit_cost_inr": None if unit_cost is None else round(unit_cost, 2),
                "estimated_cost_inr": None if est_cost is None else round(est_cost, 2),
                "fx_missing": unit_cost is None,
            })

        pre_event_total = pre_disruption_baseline_cost(enriched_allocs, offer_rows_with_fx)
        stored_extra = float(plan.get("extra_cost_inr") or 0)
        computed_extra = round(recomputed_total - pre_event_total, 2) if recomputed_total > 0 else 0.0
        extra_cost = computed_extra if (enriched_allocs and computed_extra > 0) else stored_extra
        val = plan.get("validation") or {"status": plan.get("status", "PROPOSED"), "errors": [], "warnings": []}
        errors = val.get("errors") or []
        over_cap = extra_cost > authority_limit or any("authority" in e.lower() for e in errors)
        only_authority_error = bool(errors) and all("authority" in e.lower() for e in errors)

        earliest_cutoff = imp.get("earliest_cutoff")
        eta_d = _parse_iso(latest_eta)
        cutoff_d = _parse_iso(earliest_cutoff)
        buffer_days = (cutoff_d - eta_d).days if (eta_d and cutoff_d) else None
        arrives_on_time = buffer_days is None or buffer_days >= 0

        covered_pcs = sum(int(a.get("quantity_pieces") or 0) for a in enriched_allocs)
        shortfall_pcs = int(imp.get("shortfall_pieces") or 0)

        status = str(plan.get("status") or "PROPOSED").upper()
        if status == "PENDING_APPROVAL":
            bucket = "PENDING"
        elif status in {"APPROVED", "REJECTED", "REPLAN_REQUESTED"}:
            bucket = "DECIDED"
        else:
            bucket = "DRAFT"

        items.append({
            **plan,
            "bucket": bucket,
            "strategy": plan.get("strategy") or "COST",
            "candidate_cost_inr": round(float(plan.get("candidate_cost_inr") or recomputed_total), 2),
            "extra_cost_inr": round(extra_cost, 2),
            "over_cap": over_cap,
            "can_executive_override": only_authority_error and status in {"PROPOSED", "VALIDATED", "PENDING_APPROVAL"},
            "cap_utilization_pct": round(100.0 * max(extra_cost, 0.0) / max(authority_limit, 1.0)) if authority_limit > 0 else 0,
            "allocations": enriched_allocs,
            "covered_pieces": covered_pcs,
            "latest_eta": latest_eta or "",
            "buffer_days": buffer_days,
            "impact": {
                "title": imp.get("title", inc_id),
                "event_type": imp.get("event_type", "UNKNOWN"),
                "effective_from": imp.get("effective_from", ""),
                "revenue_protected_inr": imp.get("revenue_protected_inr", 0.0),
                "margin_protected_inr": imp.get("margin_protected_inr", 0.0),
                "affected_orders": imp.get("affected_orders", 0),
                "critical_orders": imp.get("critical_orders", 0),
                "shortfall_pieces": shortfall_pcs,
                "shortfall": imp.get("shortfall", {}),
                "plants": imp.get("plants", []),
                "plant_labels": imp.get("plant_labels", []),
                "earliest_cutoff": earliest_cutoff,
                "earliest_cutoff_plant": imp.get("earliest_cutoff_plant", ""),
                "order_details": imp.get("order_details", []),
                "production_deadlines": imp.get("production_deadlines", {}),
            },
            "guardrails": {
                "suppliers_active": all_active,
                "qualifications_valid": not any("qualification" in e.lower() for e in errors),
                "capacity_ok": not any("capacity" in e.lower() for e in errors),
                "within_authority": not over_cap,
                "arrives_before_cutoff": arrives_on_time,
                "otd_warnings": otd_warnings,
            },
        })

    # Sort pending requests by soonest cutoff first, then highest critical order count.
    items.sort(
        key=lambda x: (
            0 if x["bucket"] == "PENDING" else (1 if x["bucket"] == "DRAFT" else 2),
            x["impact"]["earliest_cutoff"] or "9999-12-31",
            -int(x["impact"]["critical_orders"] or 0),
            -int(x.get("version") or 0),
        )
    )

    pending = [i for i in items if i["bucket"] == "PENDING"]
    over_cap_pending = [i for i in pending if i["over_cap"]]
    approved = [i for i in items if str(i.get("status") or "").upper() == "APPROVED"]
    decided = [i for i in items if i["bucket"] == "DECIDED"]
    drafts = [i for i in items if i["bucket"] == "DRAFT"]

    # Deduplicate committed revenue/orders across APPROVED plans by incident.
    seen_approved_inc: set[str] = set()
    rev_protected = 0.0
    protected_orders = 0
    protected_critical_orders = 0
    for item in approved:
        iid = item["incident_id"]
        if iid not in seen_approved_inc:
            seen_approved_inc.add(iid)
            rev_protected += float(item["impact"]["revenue_protected_inr"] or 0)
            protected_orders += int(item["impact"]["affected_orders"] or 0)
            protected_critical_orders += int(item["impact"]["critical_orders"] or 0)

    # Deduplicate pending revenue/orders across PENDING_APPROVAL plans by incident.
    seen_pending_inc: set[str] = set()
    pending_rev = 0.0
    pending_orders = 0
    pending_critical_orders = 0
    soonest_cutoff = None
    soonest_plant = ""
    soonest_inc = ""
    for item in pending:
        iid = item["incident_id"]
        if iid not in seen_pending_inc:
            seen_pending_inc.add(iid)
            pending_rev += float(item["impact"]["revenue_protected_inr"] or 0)
            pending_orders += int(item["impact"]["affected_orders"] or 0)
            pending_critical_orders += int(item["impact"]["critical_orders"] or 0)
        dd = item["impact"]["earliest_cutoff"]
        if dd and (soonest_cutoff is None or dd < soonest_cutoff):
            soonest_cutoff = dd
            soonest_plant = item["impact"]["earliest_cutoff_plant"]
            soonest_inc = iid

    return {
        "summary": {
            "pending_count": len(pending),
            "within_cap_count": len(pending) - len(over_cap_pending),
            "over_cap_count": len(over_cap_pending),
            "approved_count": len(approved),
            "decided_count": len(decided),
            "draft_count": len(drafts),
            "revenue_protected_inr": round(rev_protected, 0),
            "protected_orders": protected_orders,
            "protected_critical_orders": protected_critical_orders,
            "pending_revenue_inr": round(pending_rev, 0),
            "pending_orders": pending_orders,
            "pending_critical_orders": pending_critical_orders,
            "exposed_orders": pending_orders,
            "critical_orders": pending_critical_orders,
            "soonest_cutoff": soonest_cutoff,
            "soonest_cutoff_plant": soonest_plant,
            "soonest_cutoff_incident": soonest_inc,
            "authority_limit_inr": authority_limit,
        },
        "items": items,
        "total": len(items),
    }
