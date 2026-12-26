"""Deterministic, read-only analytics builder for the Overview control room."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from typing import Any

from .config import Settings
from .repositories import SupabaseRepository

RELIABILITY_GAP_WARN_PCT = 15.0


def _safe_select(repository: SupabaseRepository, table: str, columns: str = "*") -> list[dict[str, Any]]:
    """Read optional runtime tables or reporting views without failing the Overview."""

    try:
        return repository.select(table, columns)
    except Exception:
        return []


def _parse_iso_date(value: str | None) -> date | None:
    """Parse an ISO date prefix safely."""

    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _is_tariff_hit(
    country_code: str,
    hs_code: str,
    policies: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Return the highest positive tariff policy matching (origin_country, hs_code)."""

    matches = [
        policy
        for policy in policies
        if float(policy.get("rate") or 0) > 0
        and policy.get("origin_country") == country_code
        and policy.get("hs_code") == hs_code
    ]
    if not matches:
        return None
    return max(matches, key=lambda row: float(row.get("rate") or 0))


def build_overview_payload(repository: SupabaseRepository, settings: Settings) -> dict[str, Any]:
    """Compute executive KPIs, multi-plant shortfalls, suppliers, and governance state."""

    snapshot_str = settings.business_snapshot_date
    snapshot_date = _parse_iso_date(snapshot_str) or date(2026, 11, 2)

    plants_rows = repository.select("plants")
    customers_rows = repository.select("customers")
    orders_rows = repository.select("sales_orders")
    order_lines_rows = repository.select("sales_order_lines")
    products_rows = repository.select("products")
    bom_rows = repository.select("bom")
    components_rows = repository.select("components")
    inventory_rows = repository.select("inventory")
    inbound_rows = repository.select("inbound_shipments")
    suppliers_rows = repository.select("suppliers")
    capacity_rows = repository.select("supplier_capacity")
    offers_rows = repository.select("supplier_offers")
    tariff_rows = repository.select("tariff_policies")
    disruptions_rows = repository.select("disruptions")
    messages_rows = _safe_select(repository, "supplier_messages")
    reliability_rows = _safe_select(repository, "v_supplier_historical_reliability")

    # Runtime governance tables (safe fallback when not yet populated/migrated).
    plans_rows = _safe_select(repository, "plans")
    approvals_rows = _safe_select(repository, "approvals")
    notifications_rows = _safe_select(repository, "notifications")
    workflow_runs_rows = _safe_select(repository, "workflow_runs")
    try:
        incident_statuses = repository.incident_statuses()
    except Exception:
        incident_statuses = {}
    try:
        authority_cap_inr = float(repository.approval_authority(settings.extra_cost_authority_inr))
    except Exception:
        authority_cap_inr = float(settings.extra_cost_authority_inr)

    plants_map = {row["plant_id"]: row for row in plants_rows}
    customers_map = {row["customer_id"]: row for row in customers_rows}
    products_map = {row["product_id"]: row for row in products_rows}
    components_map = {row["component_id"]: row for row in components_rows}
    suppliers_map = {row["supplier_id"]: row for row in suppliers_rows}
    tariffs_map = {row["policy_id"]: row for row in tariff_rows}
    reliability_map = {row["supplier_id"]: row for row in reliability_rows}

    # Max spare capacity per supplier (current snapshot).
    supplier_spare_cap: dict[str, int] = defaultdict(int)
    for cap in capacity_rows:
        sid = cap.get("supplier_id", "")
        supplier_spare_cap[sid] = max(supplier_spare_cap[sid], int(cap.get("spare_pieces") or 0))

    # BOM lookups: product -> [(component_id, pieces_per_product)] and product -> set(component_ids).
    bom_by_product: dict[str, list[tuple[str, int]]] = defaultdict(list)
    product_components: dict[str, set[str]] = defaultdict(set)
    for row in bom_rows:
        pid = row["product_id"]
        cid = row["component_id"]
        bom_by_product[pid].append((cid, int(row.get("pieces_per_product") or 0)))
        product_components[pid].add(cid)

    lines_by_order: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for line in order_lines_rows:
        lines_by_order[line["order_id"]].append(line)

    # Stock & inbound aggregates.
    available_by_pair: dict[tuple[str, str], int] = {}
    total_available = 0
    total_reserved = 0
    total_quarantined = 0
    quarantined_skus = 0
    for inv in inventory_rows:
        on_hand = int(inv.get("on_hand_pieces") or 0)
        reserved = int(inv.get("reserved_elsewhere_pieces") or 0)
        quarantine = int(inv.get("quarantine_pieces") or 0)
        avail = max(on_hand - reserved - quarantine, 0)
        available_by_pair[(inv["plant_id"], inv["component_id"])] = avail
        total_available += avail
        total_reserved += reserved
        total_quarantined += quarantine
        if quarantine > 0:
            quarantined_skus += 1

    confirmed_inbound_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    inbound_by_supplier_comp: dict[tuple[str, str], int] = defaultdict(int)
    confirmed_inbound_pcs = 0
    pending_inbound_pcs = 0
    cancelled_inbound_pcs = 0
    for ship in inbound_rows:
        qty = int(ship.get("quantity_pieces") or 0)
        status = str(ship.get("status") or "").upper()
        if status == "CONFIRMED":
            confirmed_inbound_pcs += qty
            confirmed_inbound_by_pair[(ship["plant_id"], ship["component_id"])] += qty
            inbound_by_supplier_comp[(ship["supplier_id"], ship["component_id"])] += qty
        elif status == "PENDING":
            pending_inbound_pcs += qty
            inbound_by_supplier_comp[(ship["supplier_id"], ship["component_id"])] += qty
        elif status == "CANCELLED":
            cancelled_inbound_pcs += qty

    # Open orders expansion (revenue/margin strictly deduplicated per sales_order_line).
    open_orders = [row for row in orders_rows if str(row.get("status") or "").upper() == "OPEN"]
    demand_by_pair: dict[tuple[str, str], int] = defaultdict(int)
    plant_open_orders: dict[str, int] = defaultdict(int)
    plant_open_revenue: dict[str, float] = defaultdict(float)
    total_open_revenue = 0.0

    order_meta: dict[str, dict[str, Any]] = {}
    for order in open_orders:
        oid = order["order_id"]
        pid = order["plant_id"]
        customer = customers_map.get(order.get("customer_id"), {})
        priority = str(customer.get("priority") or "NORMAL").upper()
        order_rev = 0.0
        order_margin = 0.0
        used_components: set[str] = set()
        for line in lines_by_order.get(oid, []):
            qty = int(line.get("quantity") or 0)
            unit_rev = float(line.get("unit_revenue_inr") or 0)
            prod = products_map.get(line.get("product_id"), {})
            margin_rate = float(prod.get("contribution_margin_rate") or 0)
            line_rev = qty * unit_rev
            order_rev += line_rev
            order_margin += line_rev * margin_rate
            prod_id = line.get("product_id", "")
            used_components.update(product_components.get(prod_id, set()))
            for comp_id, pcs_per_prod in bom_by_product.get(prod_id, []):
                demand_by_pair[(pid, comp_id)] += qty * pcs_per_prod
        plant_open_orders[pid] += 1
        plant_open_revenue[pid] += order_rev
        total_open_revenue += order_rev
        order_meta[oid] = {
            "plant_id": pid,
            "priority": priority,
            "due_date": str(order.get("due_date") or "")[:10],
            "revenue_inr": order_rev,
            "margin_inr": order_margin,
            "components": used_components,
        }

    # Shortfalls across ALL monitored plants.
    net_gap_by_pair: dict[tuple[str, str], int] = {}
    plant_demanded_skus: dict[str, int] = defaultdict(int)
    plant_short_skus: dict[str, int] = defaultdict(int)
    plant_shortfall_pcs: dict[str, int] = defaultdict(int)
    for (plant_id, comp_id), demand in demand_by_pair.items():
        plant_demanded_skus[plant_id] += 1
        avail = available_by_pair.get((plant_id, comp_id), 0)
        confirmed = confirmed_inbound_by_pair.get((plant_id, comp_id), 0)
        gap = max(demand - avail - confirmed, 0)
        net_gap_by_pair[(plant_id, comp_id)] = gap
        if gap > 0:
            plant_short_skus[plant_id] += 1
            plant_shortfall_pcs[plant_id] += gap

    # Active (non-RESOLVED) incidents and their blast radius.
    active_incidents: list[dict[str, Any]] = []
    exposed_order_ids_all: set[str] = set()
    affected_components_all: set[str] = set()
    affected_plants_all: set[str] = set()
    active_tariff_policies: list[dict[str, Any]] = []

    approved_by_incident: dict[str, str] = {}
    for row in plans_rows:
        if str(row.get("status") or "").upper() == "APPROVED":
            iid = str(row.get("incident_id") or "")
            pid = str(row.get("plan_id") or "")
            if iid and pid:
                approved_by_incident[iid] = pid

    for row in disruptions_rows:
        event_id = str(row.get("event_id") or "")
        status = str(incident_statuses.get(event_id, {}).get("status") or "OPEN").upper()
        if status == "RESOLVED":
            continue
        if event_id in approved_by_incident:
            status = "PLAN_APPROVED"
        policy = tariffs_map.get(row.get("policy_id")) if row.get("policy_id") else None
        if policy and float(policy.get("rate") or 0) > 0:
            active_tariff_policies.append(policy)
        affected_comps: set[str] = set()
        if policy and policy.get("hs_code"):
            hs = str(policy["hs_code"])
            affected_comps = {
                cid for cid, comp in components_map.items() if str(comp.get("hs_code") or "") == hs
            }
        else:
            affected_comps = {cid for (_, cid), gap in net_gap_by_pair.items() if gap > 0}

        exposed_ids: set[str] = set()
        critical_cnt = 0
        rev_at_risk = 0.0
        margin_at_risk = 0.0
        inc_plants: set[str] = set()
        due_dates: list[str] = []
        cutoffs: list[str] = []

        for oid, meta in order_meta.items():
            if meta["components"] & affected_comps:
                exposed_ids.add(oid)
                exposed_order_ids_all.add(oid)
                inc_plants.add(meta["plant_id"])
                if meta["priority"] == "CRITICAL":
                    critical_cnt += 1
                rev_at_risk += meta["revenue_inr"]
                margin_at_risk += meta["margin_inr"]
                due = _parse_iso_date(meta["due_date"])
                if due:
                    due_dates.append(due.isoformat())
                    prod_days = int(plants_map.get(meta["plant_id"], {}).get("production_days") or 0)
                    cutoffs.append((due - timedelta(days=prod_days)).isoformat())

        shortfall_pcs = sum(
            gap for (pid, cid), gap in net_gap_by_pair.items() if cid in affected_comps and gap > 0
        )
        tariff_hit_suppliers: set[str] = set()
        if policy and float(policy.get("rate") or 0) > 0:
            for offer in offers_rows:
                if offer.get("component_id") in affected_comps:
                    sup = suppliers_map.get(offer.get("supplier_id"), {})
                    if int(sup.get("active") or 0) == 1 and sup.get("country_code") == policy.get("origin_country"):
                        tariff_hit_suppliers.add(sup["supplier_id"])

        affected_components_all.update(affected_comps)
        affected_plants_all.update(inc_plants)

        effective_str = str(row.get("effective_from") or "")[:10]
        eff_date = _parse_iso_date(effective_str)
        days_until = (eff_date - snapshot_date).days if eff_date else None
        is_high = shortfall_pcs > 0 or len(exposed_ids) > 0

        active_incidents.append({
            "incident_id": event_id,
            "title": str(row.get("title") or event_id),
            "event_type": str(row.get("event_type") or "UNKNOWN"),
            "policy_id": row.get("policy_id") or "",
            "tariff_rate_pct": round(float(policy.get("rate") or 0) * 100, 1) if policy else 0.0,
            "effective_from": effective_str,
            "days_until_effective": days_until,
            "severity": "HIGH" if is_high else "LOW",
            "status": status,
            "approved_plan_id": approved_by_incident.get(event_id, ""),
            "route": "HUMAN_REQUIRED" if is_high else "AUTO_COMPLETE",
            "affected_plants": sorted(inc_plants),
            "exposed_orders": len(exposed_ids),
            "critical_orders": critical_cnt,
            "revenue_at_risk_inr": round(rev_at_risk, 0),
            "margin_at_risk_inr": round(margin_at_risk, 0),
            "shortfall_pieces": shortfall_pcs,
            "tariff_hit_suppliers": len(tariff_hit_suppliers),
            "earliest_cutoff": min(cutoffs) if cutoffs else None,
            "earliest_due": min(due_dates) if due_dates else None,
            "affected_components": sorted(affected_comps),
        })

    active_incidents.sort(
        key=lambda item: (
            0 if item["severity"] == "HIGH" else 1,
            item["days_until_effective"] if item["days_until_effective"] is not None else 9999,
            item["incident_id"],
        )
    )

    # Global deduplicated revenue/margin at risk across all open incidents.
    revenue_at_risk = sum(order_meta[oid]["revenue_inr"] for oid in exposed_order_ids_all)
    margin_at_risk = sum(order_meta[oid]["margin_inr"] for oid in exposed_order_ids_all)
    exposed_critical_orders = sum(1 for oid in exposed_order_ids_all if order_meta[oid]["priority"] == "CRITICAL")

    # Detailed shortfall rows with tariff-free recovery readiness.
    shortfalls: list[dict[str, Any]] = []
    pre_tariff_arrivals: list[str] = []
    for (plant_id, comp_id), gap in sorted(net_gap_by_pair.items(), key=lambda item: -item[1]):
        if gap <= 0:
            continue
        comp = components_map.get(comp_id, {})
        hs_code = str(comp.get("hs_code") or "")
        matching_offers = [
            offer
            for offer in offers_rows
            if offer.get("plant_id") == plant_id
            and offer.get("component_id") == comp_id
            and (_parse_iso_date(offer.get("valid_until")) or snapshot_date) >= snapshot_date
            and int(suppliers_map.get(offer.get("supplier_id"), {}).get("active") or 0) == 1
        ]
        # Accumulate tariff-free offer capacity capped per supplier spare capacity.
        used_by_supplier: dict[str, int] = defaultdict(int)
        tariff_free_cap = 0
        domestic_cap = 0
        earliest_eta: str | None = None
        earliest_origin = ""
        for offer in sorted(matching_offers, key=lambda row: str(row.get("expected_arrival_date") or "")):
            sid = offer["supplier_id"]
            sup = suppliers_map.get(sid, {})
            origin = str(sup.get("country_code") or "")
            policy = _is_tariff_hit(origin, hs_code, active_tariff_policies or tariff_rows)
            import_date = _parse_iso_date(offer.get("import_date") or offer.get("expected_arrival_date"))
            eff_date = _parse_iso_date(policy.get("effective_from")) if policy else None
            is_tariff_free = policy is None or (import_date is not None and eff_date is not None and import_date < eff_date)
            if not is_tariff_free:
                continue
            spare_left = max(supplier_spare_cap.get(sid, int(offer.get("offer_cap_pieces") or 0)) - used_by_supplier[sid], 0)
            usable = min(int(offer.get("offer_cap_pieces") or 0), spare_left)
            if usable <= 0:
                continue
            used_by_supplier[sid] += usable
            tariff_free_cap += usable
            if origin == "IN":
                domestic_cap += usable
            eta = str(offer.get("expected_arrival_date") or "")[:10]
            if eta:
                if eff_date is None or (import_date is not None and import_date < eff_date):
                    pre_tariff_arrivals.append(eta)
                if earliest_eta is None or eta < earliest_eta:
                    earliest_eta = eta
                    earliest_origin = origin

        coverage_pct = min(100, round(100.0 * tariff_free_cap / gap)) if gap > 0 else 100
        exposed_pcs = max(gap - tariff_free_cap, 0)
        if domestic_cap >= gap:
            status_label = "Domestic covered"
            status_tone = "ok"
        elif exposed_pcs == 0:
            status_label = "Tariff-free covered"
            status_tone = "ok"
        else:
            status_label = f"{exposed_pcs:,} pcs exposed"
            status_tone = "degraded"

        shortfalls.append({
            "plant_id": plant_id,
            "plant_name": plants_map.get(plant_id, {}).get("name", plant_id),
            "component_id": comp_id,
            "component_name": comp.get("name", comp_id),
            "hs_code": hs_code,
            "demand_pieces": demand_by_pair[(plant_id, comp_id)],
            "available_pieces": available_by_pair.get((plant_id, comp_id), 0),
            "confirmed_inbound_pieces": confirmed_inbound_by_pair.get((plant_id, comp_id), 0),
            "net_gap_pieces": gap,
            "tariff_free_cap_pieces": tariff_free_cap,
            "tariff_free_pct": coverage_pct,
            "exposed_pieces": exposed_pcs,
            "earliest_eta": earliest_eta or "",
            "earliest_origin": earliest_origin,
            "status_label": status_label,
            "status_tone": status_tone,
        })

    # All-plants summary (always includes every plant in the network).
    plants_summary = [
        {
            "plant_id": row["plant_id"],
            "name": row.get("name", row["plant_id"]),
            "city": row.get("city", ""),
            "production_days": int(row.get("production_days") or 0),
            "open_orders": plant_open_orders.get(row["plant_id"], 0),
            "open_revenue_inr": round(plant_open_revenue.get(row["plant_id"], 0.0), 0),
            "demanded_skus": plant_demanded_skus.get(row["plant_id"], 0),
            "short_skus": plant_short_skus.get(row["plant_id"], 0),
            "net_shortfall_pieces": plant_shortfall_pcs.get(row["plant_id"], 0),
            "disrupted": plant_short_skus.get(row["plant_id"], 0) > 0 or row["plant_id"] in affected_plants_all,
        }
        for row in sorted(plants_rows, key=lambda item: item["plant_id"])
    ]

    # Impacted & recovery suppliers for components touched by open incidents.
    supplier_comps: dict[str, set[str]] = defaultdict(set)
    supplier_offer_cap: dict[str, int] = defaultdict(int)
    supplier_tariff_hit: dict[str, float] = {}
    for offer in offers_rows:
        cid = offer.get("component_id", "")
        if cid not in affected_components_all:
            continue
        sid = offer.get("supplier_id", "")
        sup = suppliers_map.get(sid)
        if not sup or int(sup.get("active") or 0) != 1:
            continue
        supplier_comps[sid].add(cid)
        supplier_offer_cap[sid] += int(offer.get("offer_cap_pieces") or 0)
        hs_code = str(components_map.get(cid, {}).get("hs_code") or "")
        hit = _is_tariff_hit(str(sup.get("country_code") or ""), hs_code, active_tariff_policies or tariff_rows)
        if hit:
            supplier_tariff_hit[sid] = max(supplier_tariff_hit.get(sid, 0.0), round(float(hit.get("rate") or 0) * 100, 1))

    impacted_suppliers: list[dict[str, Any]] = []
    for sid, comps in supplier_comps.items():
        sup = suppliers_map[sid]
        stated_otd = round(float(sup.get("on_time_rate") or 0) * 100, 1)
        rel = reliability_map.get(sid)
        hist_otd = round(float(rel["historical_otd_pct"]), 1) if rel and rel.get("historical_otd_pct") is not None else None
        gap_warn = hist_otd is not None and (stated_otd - hist_otd) >= RELIABILITY_GAP_WARN_PCT
        tariff_pct = supplier_tariff_hit.get(sid, 0.0)
        inbound_cnt = sum(inbound_by_supplier_comp.get((sid, cid), 0) for cid in comps)
        impacted_suppliers.append({
            "supplier_id": sid,
            "name": sup.get("name", sid),
            "country_code": sup.get("country_code", ""),
            "components": sorted(comps),
            "category": "TARIFF_HIT" if tariff_pct > 0 else "RECOVERY_ALT",
            "tariff_rate_pct": tariff_pct,
            "spare_capacity_pieces": supplier_spare_cap.get(sid, 0),
            "offer_cap_pieces": supplier_offer_cap[sid],
            "active_inbound_pieces": inbound_cnt,
            "stated_otd_pct": stated_otd,
            "historical_otd_pct": hist_otd,
            "reliability_warning": gap_warn,
        })
    impacted_suppliers.sort(key=lambda item: (0 if item["category"] == "TARIFF_HIT" else 1, item["supplier_id"]))

    # 5-node milestone timeline for the soonest high-risk incident.
    lead_incident = active_incidents[0] if active_incidents else None
    timeline: list[dict[str, str]] = []
    if lead_incident:
        timeline.append({"date": snapshot_date.isoformat(), "label": "Snapshot", "tone": "ok"})
        if pre_tariff_arrivals:
            min_eta = min(pre_tariff_arrivals)
            max_eta = max(
                (eta for eta in pre_tariff_arrivals if not lead_incident["effective_from"] or eta < lead_incident["effective_from"]),
                default=min_eta,
            )
            eta_label = min_eta if min_eta == max_eta else f"{min_eta[5:]}–{max_eta[8:]}"
            timeline.append({"date": eta_label, "label": "Pre-tariff offers", "tone": "ok"})
        if lead_incident["effective_from"]:
            rate_label = (
                f"+{int(lead_incident['tariff_rate_pct'])}% Tariff"
                if lead_incident["tariff_rate_pct"] > 0
                else "Effective date"
            )
            timeline.append({"date": lead_incident["effective_from"], "label": rate_label, "tone": "degraded"})
        if lead_incident["earliest_cutoff"]:
            plant_tag = lead_incident["affected_plants"][0] if lead_incident["affected_plants"] else "Plant"
            timeline.append({"date": lead_incident["earliest_cutoff"], "label": f"{plant_tag} Cutoff", "tone": "offline"})
        if lead_incident["earliest_due"]:
            timeline.append({"date": lead_incident["earliest_due"], "label": "First Due", "tone": "offline"})

    # Overall historical vs stated OTD.
    active_suppliers = [row for row in suppliers_rows if int(row.get("active") or 0) == 1]
    overall_stated_otd = (
        round(sum(float(row.get("on_time_rate") or 0) * 100 for row in active_suppliers) / len(active_suppliers), 1)
        if active_suppliers
        else None
    )
    total_po_count = sum(int(row.get("po_count") or 0) for row in reliability_rows)
    overall_hist_otd = (
        round(
            sum(float(row.get("historical_otd_pct") or 0) * int(row.get("po_count") or 0) for row in reliability_rows)
            / total_po_count,
            1,
        )
        if total_po_count > 0
        else None
    )

    # Governance counts from runtime tables.
    plans_pending = sum(1 for row in plans_rows if str(row.get("status") or "").upper() in {"PROPOSED", "VALIDATED"})
    plans_approved = sum(1 for row in plans_rows if str(row.get("status") or "").upper() == "APPROVED")
    plans_rejected = sum(1 for row in plans_rows if str(row.get("status") or "").upper() == "REJECTED")
    notif_pending = sum(1 for row in notifications_rows if str(row.get("status") or "").upper() in {"PENDING", "RETRY"})
    notif_failed = sum(1 for row in notifications_rows if str(row.get("status") or "").upper() == "FAILED")

    sorted_messages = sorted(messages_rows, key=lambda row: str(row.get("received_at") or ""), reverse=True)
    supplier_signals = [
        {
            "supplier_id": row.get("supplier_id", ""),
            "component_id": row.get("component_id") or "",
            "subject": row.get("subject", "Supplier message"),
            "received_at": str(row.get("received_at") or "")[:10],
            "untrusted": True,
        }
        for row in sorted_messages[:3]
    ]

    soonest_tariff = lead_incident["days_until_effective"] if lead_incident else None
    high_risk_cnt = sum(1 for item in active_incidents if item["severity"] == "HIGH")

    return {
        "snapshot_date": snapshot_date.isoformat(),
        "kpis": {
            "revenue_at_risk_inr": round(revenue_at_risk, 0),
            "margin_at_risk_inr": round(margin_at_risk, 0),
            "total_open_revenue_inr": round(total_open_revenue, 0),
            "open_orders": len(open_orders),
            "exposed_orders": len(exposed_order_ids_all),
            "exposed_critical_orders": exposed_critical_orders,
            "net_shortfall_pieces": sum(item["net_gap_pieces"] for item in shortfalls),
            "short_sku_count": len(shortfalls),
            "monitored_plants": len(plants_summary),
            "active_incidents_count": len(active_incidents),
            "high_risk_incidents_count": high_risk_cnt,
            "soonest_tariff_days": soonest_tariff,
            "soonest_tariff_date": lead_incident["effective_from"] if lead_incident else None,
            "soonest_tariff_policy": lead_incident["policy_id"] if lead_incident else None,
            "soonest_tariff_rate_pct": lead_incident["tariff_rate_pct"] if lead_incident else 0.0,
            "plans_pending": plans_pending,
            "plans_approved": plans_approved,
            "authority_cap_inr": authority_cap_inr,
        },
        "active_incidents": active_incidents,
        "timeline": timeline,
        "plants": plants_summary,
        "shortfalls": shortfalls,
        "impacted_suppliers": impacted_suppliers,
        "stock_health": {
            "confirmed_inbound_pcs": confirmed_inbound_pcs,
            "pending_inbound_pcs": pending_inbound_pcs,
            "cancelled_inbound_pcs": cancelled_inbound_pcs,
            "available_pcs": total_available,
            "reserved_pcs": total_reserved,
            "quarantined_pcs": total_quarantined,
            "quarantined_skus": quarantined_skus,
        },
        "governance": {
            "plans_proposed": plans_pending,
            "plans_approved": plans_approved,
            "plans_rejected": plans_rejected,
            "plans_total": len(plans_rows),
            "approvals_count": len(approvals_rows),
            "workflow_runs_count": len(workflow_runs_rows),
            "notifications_pending": notif_pending,
            "notifications_failed": notif_failed,
            "authority_cap_inr": authority_cap_inr,
            "overall_historical_otd_pct": overall_hist_otd,
            "overall_stated_otd_pct": overall_stated_otd,
            "total_po_count": total_po_count,
            "total_supplier_messages": len(messages_rows),
        },
        "supplier_signals": supplier_signals,
    }
