"""Read-only semantic tool-calling layer for the SetuForge operations assistant.

Why Semantic Tool Calling (instead of raw Text-to-SQL):
- Constant O(1) prompt size: only 8 compact tool signatures enter the planner
  prompt (~450 tokens), never raw table rows or full database DDL.
- Guaranteed business-rule fidelity: tools reuse ImpactCalculator, rules.py
  (effective_tariff_rate, pre_disruption_baseline_cost, landed_cost_per_piece),
  and build_overview_payload so Assistant answers match Overview, Incident Room,
  and Approval Queue exactly without BOM fan-out bugs.
- Zero raw SQL surface: strictly read-only, allowlisted Supabase REST reads.
"""

from __future__ import annotations

import logging
import re
from datetime import date, timedelta
from typing import Any

from .config import Settings
from .impact import ImpactCalculator
from .overview import build_overview_payload
from .rag import local_search
from .repositories import (
    PineconeEvidenceStore,
    SupabaseOperationsRepository,
    SupabaseRepository,
)
from .rules import (
    effective_tariff_rate,
    pre_disruption_baseline_cost,
    resolve_fx_rate,
)

logger = logging.getLogger(__name__)

_MAX_MATCHED_ENTITIES = 6
_MAX_TOOL_CALLS = 4
_DEFAULT_ROW_LIMIT = 25

TOOL_PLANNER_PROMPT = """
You are the read-only query router for SetuForge Electronics.
Select 1 to 4 read-only tools that retrieve the exact structured facts and/or
document rules needed to answer the user's question.
Pass IDs or natural names directly (e.g., plant="Pune" or "PL01",
component="Control MCU" or "C01", supplier="Sahyadri" or "S03").
Never invent data or request writes. If the question asks about policy rules,
tariff notices, or operating procedures, include search_documents.
If the question is a follow-up referring to prior results, infer the relevant
entities from the conversation history.
""".strip()

ASSISTANT_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_open_orders",
            "description": "List open customer sales orders, production cutoffs, and deduplicated revenue. Filter by component, plant, customer, or priority (ID or natural name).",
            "parameters": {
                "type": "object",
                "properties": {
                    "component": {"type": "string", "description": "Component ID or name, e.g. C01 or Control MCU."},
                    "plant": {"type": "string", "description": "Plant ID, name, or city, e.g. PL01 or Pune."},
                    "customer": {"type": "string", "description": "Customer ID or name."},
                    "priority": {"type": "string", "enum": ["CRITICAL", "HIGH", "NORMAL", "LOW"]},
                    "limit": {"type": "integer", "default": 25},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_inventory_and_inbound",
            "description": "Return usable stock (on_hand - reserved_elsewhere - quarantine) and inbound shipments grouped by status (CONFIRMED, PENDING, CANCELLED).",
            "parameters": {
                "type": "object",
                "properties": {
                    "component": {"type": "string", "description": "Component ID or name."},
                    "plant": {"type": "string", "description": "Plant ID, name, or city."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_incident_impact",
            "description": "Calculate deterministic disruption impact (affected orders, shortfalls, deadlines, revenue at risk) for an incident.",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident_id": {"type": "string", "description": "Disruption/event ID, e.g. EVT001."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_supplier_offers",
            "description": "Compare supplier quotes with capacity, qualification validity, FX normalization, import_date-gated tariff rate, and landed INR/piece.",
            "parameters": {
                "type": "object",
                "properties": {
                    "component": {"type": "string", "description": "Component ID or name."},
                    "supplier": {"type": "string", "description": "Supplier ID or name."},
                    "plant": {"type": "string", "description": "Plant ID, name, or city."},
                    "incident_id": {"type": "string", "description": "Incident ID for tariff policy lookup (default EVT001)."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_supplier_reliability",
            "description": "Return supplier stated vs. historical OTD, quality rate, active status, and recent untrusted supplier messages.",
            "parameters": {
                "type": "object",
                "properties": {
                    "supplier": {"type": "string", "description": "Supplier ID or name."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_plans_and_approvals",
            "description": "Inspect persisted recovery plans, statuses (APPROVED, PENDING_APPROVAL, SUPERSEDED, VALIDATED, PROPOSED), true extra cost vs baseline, and notifications.",
            "parameters": {
                "type": "object",
                "properties": {
                    "incident_id": {"type": "string", "description": "Optional incident ID filter."},
                    "status": {"type": "string", "description": "Optional plan status filter, e.g. APPROVED."},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_network_overview",
            "description": "Return the executive 3-plant overview: KPIs, revenue at risk, active incidents, shortfalls, and authority cap.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_documents",
            "description": "Search unstructured operational documents (operating rules, tariff notices, qualification notes, supplier messages).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Concise search query."},
                },
                "required": ["query"],
            },
        },
    },
]


def _norm(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip().lower())


def _safe_select(repository: SupabaseRepository, table: str) -> list[dict[str, Any]]:
    if getattr(repository, "client", None) is None:
        return []
    try:
        return repository.select(table)
    except Exception:
        logger.warning("assistant_table_read_skipped table=%s", table)
        return []


def _parse_deadline(due_date: Any, production_days: int) -> str:
    raw = str(due_date or "")[:10]
    if not raw:
        return ""
    try:
        return (date.fromisoformat(raw) - timedelta(days=int(production_days or 0))).isoformat()
    except ValueError:
        return raw


def _match_id(query: str | None, rows: list[dict[str, Any]], id_key: str, text_keys: tuple[str, ...]) -> set[str]:
    """Resolve an ID or natural name substring against a dimension table."""

    if not query:
        return set()
    q = _norm(query)
    if not q:
        return set()
    exact: set[str] = set()
    partial: set[str] = set()
    for row in rows:
        rid = str(row.get(id_key) or "")
        if not rid:
            continue
        if _norm(rid) == q:
            exact.add(rid)
            continue
        haystack = " ".join(_norm(row.get(k)) for k in text_keys if row.get(k))
        if q in haystack or (len(haystack) >= 4 and haystack in q):
            partial.add(rid)
    return exact if exact else partial


class AssistantToolExecutor:
    """Deterministic, read-only executor for the 8 semantic assistant tools."""

    def __init__(
        self,
        repository: SupabaseRepository,
        operations_repository: SupabaseOperationsRepository,
        settings: Settings,
        evidence_store: PineconeEvidenceStore | None = None,
        local_chunks: list[dict[str, Any]] | None = None,
    ) -> None:
        self.repository = repository
        self.operations_repository = operations_repository
        self.settings = settings
        self.evidence_store = evidence_store
        self.local_chunks = local_chunks or []
        self._table_cache: dict[str, list[dict[str, Any]]] = {}

    def _table(self, name: str) -> list[dict[str, Any]]:
        if name not in self._table_cache:
            self._table_cache[name] = _safe_select(self.repository, name)
        return self._table_cache[name]

    def _is_configured(self) -> bool:
        return getattr(self.repository, "client", None) is not None

    def extract_matched_entities(self, question: str) -> list[str]:
        """Return only the entities explicitly mentioned in ``question`` (O(1) prompt)."""

        if not self._is_configured() or not question.strip():
            return []
        q_low = question.lower()
        tokens = set(re.findall(r"[a-z0-9_-]+", q_low))
        matches: list[str] = []

        for row in self._table("plants"):
            pid = str(row.get("plant_id") or "")
            name = str(row.get("name") or "")
            city = str(row.get("city") or "")
            if pid.lower() in tokens or (city and city.lower() in q_low) or (name and name.lower() in q_low):
                matches.append(f"{pid} = {name} ({city}, {row.get('production_days', '?')}d lead)")

        for row in self._table("components"):
            cid = str(row.get("component_id") or "")
            name = str(row.get("name") or "")
            if cid.lower() in tokens or (len(name) >= 4 and name.lower() in q_low):
                matches.append(f"{cid} = {name} (HS {row.get('hs_code', '—')})")

        for row in self._table("suppliers"):
            sid = str(row.get("supplier_id") or "")
            name = str(row.get("name") or "")
            first_word = name.split()[0].lower() if name else ""
            if (
                sid.lower() in tokens
                or (len(name) >= 5 and name.lower() in q_low)
                or (len(first_word) >= 5 and first_word in tokens)
            ):
                matches.append(f"{sid} = {name} ({row.get('country_code', '')})")

        for row in self._table("disruptions"):
            eid = str(row.get("event_id") or "")
            if eid and eid.lower() in tokens:
                matches.append(f"{eid} = {row.get('title', eid)}")

        return matches[:_MAX_MATCHED_ENTITIES]

    def fallback_tool_calls(self, question: str, matched_entities: list[str] | None = None) -> list[dict[str, Any]]:
        """Deterministic router used when the LLM is unconfigured or returns no tool calls."""

        q = question.lower()
        calls: list[dict[str, Any]] = []
        matched = " ".join(matched_entities or [])

        plant_match = re.search(r"\b(PL\d{2})\b", f"{question} {matched}", re.IGNORECASE)
        comp_match = re.search(r"\b(C\d{2})\b", f"{question} {matched}", re.IGNORECASE)
        sup_match = re.search(r"\b(S\d{2})\b", f"{question} {matched}", re.IGNORECASE)
        evt_match = re.search(r"\b(EVT\d{3})\b", f"{question} {matched}", re.IGNORECASE)

        if any(w in q for w in ("order", "customer", "depend", "deadline", "cutoff")):
            args: dict[str, Any] = {}
            if comp_match:
                args["component"] = comp_match.group(1).upper()
            if plant_match:
                args["plant"] = plant_match.group(1).upper()
            if "critical" in q:
                args["priority"] = "CRITICAL"
            calls.append({"name": "get_open_orders", "arguments": args})

        if any(w in q for w in ("inventory", "stock", "inbound", "shipment", "quarantine", "usable")):
            args = {}
            if comp_match:
                args["component"] = comp_match.group(1).upper()
            if plant_match:
                args["plant"] = plant_match.group(1).upper()
            calls.append({"name": "get_inventory_and_inbound", "arguments": args})

        if any(w in q for w in ("offer", "quote", "price", "cost", "landed", "cheapest", "expedite", "compare")):
            args = {"incident_id": evt_match.group(1).upper() if evt_match else "EVT001"}
            if comp_match:
                args["component"] = comp_match.group(1).upper()
            if sup_match:
                args["supplier"] = sup_match.group(1).upper()
            if plant_match:
                args["plant"] = plant_match.group(1).upper()
            calls.append({"name": "get_supplier_offers", "arguments": args})

        if any(w in q for w in ("otd", "reliability", "on-time", "on time", "quality", "message", "email")):
            args = {"supplier": sup_match.group(1).upper()} if sup_match else {}
            calls.append({"name": "get_supplier_reliability", "arguments": args})

        if any(w in q for w in ("plan", "approv", "reserv", "notification", "authority", "extra cost")):
            args = {}
            if evt_match:
                args["incident_id"] = evt_match.group(1).upper()
            if "approved" in q:
                args["status"] = "APPROVED"
            calls.append({"name": "get_plans_and_approvals", "arguments": args})

        if any(w in q for w in ("impact", "shortfall", "gap", "blast", "evt")):
            calls.append({"name": "get_incident_impact", "arguments": {"incident_id": evt_match.group(1).upper() if evt_match else "EVT001"}})

        if any(w in q for w in ("overview", "all plants", "status", "summary", "happening")):
            calls.append({"name": "get_network_overview", "arguments": {}})

        if any(w in q for w in ("rule", "policy", "tariff", "notice", "fx", "moq", "qualification", "what changed")) or not calls:
            calls.append({"name": "search_documents", "arguments": {"query": question}})

        return calls[:_MAX_TOOL_CALLS]

    def execute_calls(self, calls: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Run allowlisted read-only tools and return ``(results, evidence_items)``."""

        handlers = {
            "get_open_orders": self._get_open_orders,
            "get_inventory_and_inbound": self._get_inventory_and_inbound,
            "get_incident_impact": self._get_incident_impact,
            "get_supplier_offers": self._get_supplier_offers,
            "get_supplier_reliability": self._get_supplier_reliability,
            "get_plans_and_approvals": self._get_plans_and_approvals,
            "get_network_overview": self._get_network_overview,
            "search_documents": self._search_documents,
        }
        results: list[dict[str, Any]] = []
        evidence: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for call in calls[:_MAX_TOOL_CALLS]:
            name = str(call.get("name") or "")
            args = call.get("arguments") or {}
            handler = handlers.get(name)
            if handler is None:
                continue
            dedup_key = (name, repr(sorted(args.items())))
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            try:
                payload, items = handler(args)
                results.append({"tool": name, "arguments": args, "data": payload})
                evidence.extend(items)
            except Exception as exc:
                logger.warning("assistant_tool_failed tool=%s error=%s", name, type(exc).__name__)
                results.append({"tool": name, "arguments": args, "error": f"Tool unavailable: {type(exc).__name__}"})
        return results, evidence

    def _get_open_orders(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._is_configured():
            return {"note": "Supabase is not configured."}, []
        plants = self._table("plants")
        components = self._table("components")
        customers = self._table("customers")
        orders = [o for o in self._table("sales_orders") if str(o.get("status") or "").upper() == "OPEN"]
        lines = self._table("sales_order_lines")
        bom = self._table("bom")

        plants_map = {r["plant_id"]: r for r in plants}
        comps_map = {r["component_id"]: r for r in components}
        cust_map = {r["customer_id"]: r for r in customers}

        plant_ids = _match_id(args.get("plant"), plants, "plant_id", ("name", "city"))
        comp_ids = _match_id(args.get("component"), components, "component_id", ("name", "hs_code"))
        cust_ids = _match_id(args.get("customer"), customers, "customer_id", ("name", "region"))
        priority_filter = str(args.get("priority") or "").upper()
        limit = max(1, min(int(args.get("limit") or _DEFAULT_ROW_LIMIT), 50))

        bom_by_product: dict[str, list[dict[str, Any]]] = {}
        for row in bom:
            bom_by_product.setdefault(row["product_id"], []).append(row)
        lines_by_order: dict[str, list[dict[str, Any]]] = {}
        for row in lines:
            lines_by_order.setdefault(row["order_id"], []).append(row)

        matched_rows: list[dict[str, Any]] = []
        total_revenue = 0.0
        critical_count = 0
        for order in orders:
            oid = order["order_id"]
            pid = str(order.get("plant_id") or "")
            cid = str(order.get("customer_id") or "")
            cust = cust_map.get(cid, {})
            prio = str(cust.get("priority") or "NORMAL").upper()
            if plant_ids and pid not in plant_ids:
                continue
            if cust_ids and cid not in cust_ids:
                continue
            if priority_filter and prio != priority_filter:
                continue

            order_lines = lines_by_order.get(oid, [])
            needed_components: dict[str, int] = {}
            order_rev = 0.0
            # Sum order revenue strictly from sales_order_lines (no BOM fan-out).
            for line in order_lines:
                qty = int(line.get("quantity") or 0)
                order_rev += qty * float(line.get("unit_revenue_inr") or 0.0)
                for b in bom_by_product.get(line.get("product_id", ""), []):
                    comp = str(b.get("component_id") or "")
                    needed_components[comp] = needed_components.get(comp, 0) + qty * int(b.get("pieces_per_product") or 0)

            if comp_ids and not (comp_ids & set(needed_components)):
                continue

            total_revenue += order_rev
            if prio == "CRITICAL":
                critical_count += 1
            plant = plants_map.get(pid, {})
            comp_qty = sum(needed_components[c] for c in comp_ids if c in needed_components) if comp_ids else None
            row_out: dict[str, Any] = {
                "order_id": oid,
                "plant_id": pid,
                "plant_name": f"{plant.get('name', pid)} ({plant.get('city', '')})".strip(" ()"),
                "customer_id": cid,
                "customer_name": cust.get("name", cid),
                "priority": prio,
                "due_date": str(order.get("due_date") or "")[:10],
                "production_deadline": _parse_deadline(order.get("due_date"), int(plant.get("production_days") or 0)),
                "order_revenue_inr": round(order_rev, 0),
            }
            if comp_qty is not None:
                row_out["required_pieces_filtered_components"] = comp_qty
            matched_rows.append(row_out)

        matched_rows.sort(key=lambda r: (r["production_deadline"] or "9999-12-31", r["order_id"]))
        comp_labels = [f"{c} ({comps_map[c].get('name', c)})" for c in sorted(comp_ids) if c in comps_map]
        payload = {
            "filters": {
                "components": comp_labels or "ALL",
                "plants": sorted(plant_ids) or "ALL",
                "priority": priority_filter or "ALL",
            },
            "total_matching_orders": len(matched_rows),
            "critical_orders": critical_count,
            "deduplicated_revenue_inr": round(total_revenue, 0),
            "orders": matched_rows[:limit],
            "truncated": len(matched_rows) > limit,
        }
        evidence = [{
            "id": "sql-open-orders",
            "score": 1.0,
            "metadata": {
                "source_id": "sales_orders + sales_order_lines + bom",
                "text": f"{len(matched_rows)} matching open order(s), {critical_count} CRITICAL, ₹{round(total_revenue):,} deduplicated revenue.",
            },
        }]
        return payload, evidence

    def _get_inventory_and_inbound(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._is_configured():
            return {"note": "Supabase is not configured."}, []
        plants = self._table("plants")
        components = self._table("components")
        suppliers_map = {r["supplier_id"]: r for r in self._table("suppliers")}
        plants_map = {r["plant_id"]: r for r in plants}
        comps_map = {r["component_id"]: r for r in components}

        plant_ids = _match_id(args.get("plant"), plants, "plant_id", ("name", "city"))
        comp_ids = _match_id(args.get("component"), components, "component_id", ("name", "hs_code"))

        inv_rows: list[dict[str, Any]] = []
        for row in self._table("inventory"):
            pid = str(row.get("plant_id") or "")
            cid = str(row.get("component_id") or "")
            if (plant_ids and pid not in plant_ids) or (comp_ids and cid not in comp_ids):
                continue
            on_hand = int(row.get("on_hand_pieces") or 0)
            reserved = int(row.get("reserved_elsewhere_pieces") or 0)
            quarantine = int(row.get("quarantine_pieces") or 0)
            inv_rows.append({
                "plant_id": pid,
                "plant_name": plants_map.get(pid, {}).get("name", pid),
                "component_id": cid,
                "component_name": comps_map.get(cid, {}).get("name", cid),
                "on_hand_pieces": on_hand,
                "reserved_elsewhere_pieces": reserved,
                "quarantine_pieces": quarantine,
                "available_pieces": on_hand - reserved - quarantine,
            })

        inbound_by_status: dict[str, int] = {}
        inbound_rows: list[dict[str, Any]] = []
        for row in self._table("inbound_shipments"):
            pid = str(row.get("plant_id") or "")
            cid = str(row.get("component_id") or "")
            if (plant_ids and pid not in plant_ids) or (comp_ids and cid not in comp_ids):
                continue
            st = str(row.get("status") or "UNKNOWN").upper()
            qty = int(row.get("quantity_pieces") or 0)
            inbound_by_status[st] = inbound_by_status.get(st, 0) + qty
            sid = str(row.get("supplier_id") or "")
            inbound_rows.append({
                "inbound_id": row.get("inbound_id"),
                "supplier": f"{sid} {suppliers_map.get(sid, {}).get('name', '')}".strip(),
                "plant_id": pid,
                "component_id": cid,
                "quantity_pieces": qty,
                "expected_arrival_date": str(row.get("expected_arrival_date") or "")[:10],
                "status": st,
            })

        payload = {
            "inventory_count": len(inv_rows),
            "total_available_pieces": sum(r["available_pieces"] for r in inv_rows),
            "inventory": inv_rows[:_DEFAULT_ROW_LIMIT],
            "inbound_pieces_by_status": inbound_by_status,
            "inbound_shipments": inbound_rows[:_DEFAULT_ROW_LIMIT],
        }
        evidence = [{
            "id": "sql-inventory-inbound",
            "score": 1.0,
            "metadata": {
                "source_id": "inventory + inbound_shipments",
                "text": f"{len(inv_rows)} inventory row(s) ({payload['total_available_pieces']:,} usable pcs); inbound by status: {inbound_by_status}.",
            },
        }]
        return payload, evidence

    def _get_incident_impact(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._is_configured():
            return {"note": "Supabase is not configured."}, []
        incident_id = str(args.get("incident_id") or "EVT001").upper()
        disruptions = {r.get("event_id"): r for r in self._table("disruptions")}
        dis = disruptions.get(incident_id, {})
        calc = ImpactCalculator(self.operations_repository).calculate(incident_id)
        statuses = {}
        try:
            statuses = self.repository.incident_statuses()
        except Exception:
            statuses = {}
        payload = {
            "incident_id": incident_id,
            "title": dis.get("title", incident_id),
            "effective_from": str(dis.get("effective_from") or "")[:10],
            "status": str(statuses.get(incident_id, {}).get("status") or "OPEN").upper(),
            "affected_orders_count": len(calc.affected_orders),
            "affected_order_ids": calc.affected_orders[:_DEFAULT_ROW_LIMIT],
            "requirements": calc.requirements,
            "available_inventory": calc.available_inventory,
            "timely_inbound": calc.timely_inbound,
            "shortfall": calc.shortfall,
            "total_shortfall_pieces": sum(max(int(v), 0) for v in calc.shortfall.values()),
            "earliest_production_deadline": min(calc.production_deadlines.values()) if calc.production_deadlines else None,
        }
        evidence = [{
            "id": f"sql-impact-{incident_id}",
            "score": 1.0,
            "metadata": {
                "source_id": f"disruptions + ImpactCalculator ({incident_id})",
                "text": f"{incident_id}: {len(calc.affected_orders)} affected order(s), {payload['total_shortfall_pieces']:,} pcs net shortfall.",
            },
        }]
        return payload, evidence

    def _get_supplier_offers(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._is_configured():
            return {"note": "Supabase is not configured."}, []
        plants = self._table("plants")
        components = self._table("components")
        suppliers = self._table("suppliers")
        suppliers_map = {r["supplier_id"]: r for r in suppliers}
        comps_map = {r["component_id"]: r for r in components}
        plants_map = {r["plant_id"]: r for r in plants}
        fx_rows = self._table("fx_rates")
        snapshot_date = self.settings.business_snapshot_date
        tariffs = self._table("tariff_policies")
        disruptions = {r.get("event_id"): r for r in self._table("disruptions")}
        capacities: dict[str, int] = {}
        for c in self._table("supplier_capacity"):
            sid = str(c.get("supplier_id") or "")
            capacities[sid] = max(capacities.get(sid, 0), int(c.get("spare_pieces") or 0))
        quals = self._table("qualifications")

        incident_id = str(args.get("incident_id") or "EVT001").upper()
        policy_id = disruptions.get(incident_id, {}).get("policy_id")
        plant_ids = _match_id(args.get("plant"), plants, "plant_id", ("name", "city"))
        comp_ids = _match_id(args.get("component"), components, "component_id", ("name", "hs_code"))
        sup_ids = _match_id(args.get("supplier"), suppliers, "supplier_id", ("name", "country_code"))

        out: list[dict[str, Any]] = []
        for offer in self._table("supplier_offers"):
            sid = str(offer.get("supplier_id") or "")
            cid = str(offer.get("component_id") or "")
            pid = str(offer.get("plant_id") or "")
            if (plant_ids and pid not in plant_ids) or (comp_ids and cid not in comp_ids) or (sup_ids and sid not in sup_ids):
                continue
            sup = suppliers_map.get(sid, {})
            comp = comps_map.get(cid, {})
            currency = str(offer.get("currency") or "INR")
            fx = resolve_fx_rate(currency, fx_rows, snapshot_date)
            pieces = max(int(offer.get("pieces_per_quote_unit") or 1), 1)
            freight = float(offer.get("freight_per_piece_inr") or 0.0)
            origin = str(sup.get("country_code") or "")
            hs = str(comp.get("hs_code") or "")
            policy = next(
                (
                    t for t in tariffs
                    if (not policy_id or t.get("policy_id") == policy_id)
                    and float(t.get("rate") or 0) > 0
                    and t.get("origin_country") == origin
                    and t.get("hs_code") == hs
                ),
                None,
            )
            import_date = str(offer.get("import_date") or offer.get("expected_arrival_date") or "")[:10]
            arrival = str(offer.get("expected_arrival_date") or "")[:10]
            tariff_rate = effective_tariff_rate(import_date, policy)
            if fx is None:
                landed_out = None
            else:
                base = float(offer.get("price_per_quote_unit") or 0.0) / pieces * fx
                landed_out = round(base + freight + (base * tariff_rate), 2)
            matching_quals = [
                q
                for q in quals
                if q.get("supplier_id") == sid and q.get("component_id") == cid and q.get("plant_id") == pid
            ]
            has_valid_approved = any(
                q.get("status") == "APPROVED"
                and str(q.get("valid_from") or "") <= arrival <= str(q.get("valid_until") or "9999-12-31")
                for q in matching_quals
            )
            qual_status = (
                "APPROVED"
                if has_valid_approved
                else (str(matching_quals[0].get("status") or "MISSING") if matching_quals else "MISSING")
            )
            out.append({
                "offer_id": offer.get("offer_id"),
                "supplier": f"{sid} {sup.get('name', '')} ({origin})".strip(),
                "component": f"{cid} {comp.get('name', '')}".strip(),
                "plant": f"{pid} {plants_map.get(pid, {}).get('name', '')}".strip(),
                "mode": offer.get("mode", "REGULAR"),
                "import_date": import_date,
                "expected_arrival_date": arrival,
                "applied_tariff_pct": round(tariff_rate * 100, 1),
                "landed_cost_inr_per_piece": landed_out,
                "fx_missing": fx is None,
                "offer_cap_pieces": int(offer.get("offer_cap_pieces") or 0),
                "supplier_spare_capacity": capacities.get(sid, 0),
                "qualification_status": qual_status,
            })

        out.sort(
            key=lambda r: (
                r["component"],
                float("inf") if r["landed_cost_inr_per_piece"] is None else r["landed_cost_inr_per_piece"],
            )
        )
        payload = {"incident_id": incident_id, "offer_count": len(out), "offers": out[:_DEFAULT_ROW_LIMIT]}
        evidence = [{
            "id": "sql-supplier-offers",
            "score": 1.0,
            "metadata": {
                "source_id": "supplier_offers + tariff_policies + supplier_capacity + qualifications",
                "text": f"Returned {len(out)} offer(s) evaluated with import_date-gated tariff for {incident_id}.",
            },
        }]
        return payload, evidence

    def _get_supplier_reliability(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._is_configured():
            return {"note": "Supabase is not configured."}, []
        suppliers = self._table("suppliers")
        sup_ids = _match_id(args.get("supplier"), suppliers, "supplier_id", ("name", "country_code"))
        rel_map = {r["supplier_id"]: r for r in self._table("v_supplier_historical_reliability")}
        msgs = self._table("supplier_messages")

        rows: list[dict[str, Any]] = []
        for sup in suppliers:
            sid = str(sup.get("supplier_id") or "")
            if sup_ids and sid not in sup_ids:
                continue
            rel = rel_map.get(sid, {})
            stated = round(float(sup.get("on_time_rate") or 0.0) * 100, 1)
            hist = round(float(rel["historical_otd_pct"]), 1) if rel.get("historical_otd_pct") is not None else None
            rows.append({
                "supplier_id": sid,
                "name": sup.get("name", sid),
                "country_code": sup.get("country_code", ""),
                "active": bool(int(sup.get("active") or 0) == 1),
                "stated_otd_pct": stated,
                "historical_otd_pct": hist,
                "quality_pass_rate_pct": round(float(sup.get("quality_pass_rate") or 0.0) * 100, 1),
            })

        recent_msgs = [
            {
                "supplier_id": m.get("supplier_id"),
                "subject": m.get("subject"),
                "received_at": str(m.get("received_at") or "")[:10],
                "untrusted": True,
            }
            for m in sorted(msgs, key=lambda x: str(x.get("received_at") or ""), reverse=True)
            if not sup_ids or str(m.get("supplier_id") or "") in sup_ids
        ][:8]

        payload = {"suppliers": rows[:_DEFAULT_ROW_LIMIT], "recent_supplier_messages": recent_msgs}
        evidence = [{
            "id": "sql-supplier-reliability",
            "score": 1.0,
            "metadata": {
                "source_id": "suppliers + v_supplier_historical_reliability + supplier_messages",
                "text": f"Returned reliability data for {len(rows)} supplier(s) and {len(recent_msgs)} untrusted message(s).",
            },
        }]
        return payload, evidence

    def _get_plans_and_approvals(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._is_configured():
            return {"note": "Supabase is not configured."}, []
        plans = self._table("plans")
        allocs = self._table("plan_allocations")
        offers_raw = self._table("supplier_offers")
        fx_rows = self._table("fx_rates")
        snapshot_date = self.settings.business_snapshot_date
        offers_with_fx = [
            {**o, "fx_rate": resolve_fx_rate(o.get("currency"), fx_rows, snapshot_date)}
            for o in offers_raw
        ]
        notifs = self._table("notifications")
        statuses = {}
        try:
            statuses = self.repository.incident_statuses()
        except Exception:
            statuses = {}

        inc_filter = str(args.get("incident_id") or "").upper()
        st_filter = str(args.get("status") or "").upper()
        allocs_by_plan: dict[str, list[dict[str, Any]]] = {}
        for a in allocs:
            allocs_by_plan.setdefault(a["plan_id"], []).append(a)
        notifs_by_plan: dict[str, dict[str, int]] = {}
        for n in notifs:
            pid = str(n.get("plan_id") or "")
            st = str(n.get("status") or "").upper()
            bucket = notifs_by_plan.setdefault(
                pid,
                {"accepted": 0, "delivered": 0, "acknowledged": 0, "sent": 0, "pending": 0, "failed": 0},
            )
            if st in {"ACCEPTED", "SENT"}:
                bucket["accepted"] += 1
                bucket["sent"] += 1
            elif st == "DELIVERED":
                bucket["delivered"] += 1
                bucket["sent"] += 1
            elif st == "ACKNOWLEDGED":
                bucket["acknowledged"] += 1
                bucket["sent"] += 1
            elif st == "FAILED":
                bucket["failed"] += 1
            else:
                bucket["pending"] += 1

        filtered = [
            p for p in plans
            if (not inc_filter or str(p.get("incident_id") or "").upper() == inc_filter)
            and (not st_filter or str(p.get("status") or "").upper() == st_filter)
        ]
        filtered.sort(key=lambda p: (0 if str(p.get("status") or "").upper() == "APPROVED" else 1, -int(p.get("version") or 0)))

        items: list[dict[str, Any]] = []
        for p in filtered[:12]:
            pid = p["plan_id"]
            p_allocs = allocs_by_plan.get(pid, [])
            baseline = pre_disruption_baseline_cost(p_allocs, offers_with_fx) if (p_allocs and offers_with_fx) else 0.0
            total_cost = float(p.get("candidate_cost_inr") or 0.0)
            extra = round(total_cost - baseline, 2) if (baseline > 0 and total_cost > 0) else float(p.get("extra_cost_inr") or 0.0)
            iid = str(p.get("incident_id") or "")
            items.append({
                "plan_id": pid,
                "incident_id": iid,
                "incident_status": str(statuses.get(iid, {}).get("status") or "OPEN").upper(),
                "version": p.get("version"),
                "strategy": p.get("strategy", "COST"),
                "status": p.get("status"),
                "candidate_cost_inr": round(total_cost, 2),
                "extra_cost_inr": extra,
                "reserved_or_allocated_pieces": sum(int(a.get("quantity_pieces") or 0) for a in p_allocs),
                "submission_note": p.get("submission_note", ""),
                "decision_note": p.get("decision_note", ""),
                "notifications": notifs_by_plan.get(pid, {"sent": 0, "pending": 0, "failed": 0}),
            })

        payload = {"total_matching_plans": len(filtered), "plans": items}
        evidence = [{
            "id": "sql-plans-approvals",
            "score": 1.0,
            "metadata": {
                "source_id": "plans + plan_allocations + incidents + notifications",
                "text": f"Returned {len(items)} of {len(filtered)} matching plan(s).",
            },
        }]
        return payload, evidence

    def _get_network_overview(self, _args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if not self._is_configured():
            return {"note": "Supabase is not configured."}, []
        ov = build_overview_payload(self.repository, self.settings)
        payload = {
            "snapshot_date": ov.get("snapshot_date"),
            "kpis": ov.get("kpis"),
            "plants": ov.get("plants"),
            "active_incidents": ov.get("active_incidents"),
            "shortfalls": (ov.get("shortfalls") or [])[:10],
        }
        evidence = [{
            "id": "sql-network-overview",
            "score": 1.0,
            "metadata": {
                "source_id": "overview (3 plants + KPIs + active incidents)",
                "text": f"Snapshot {ov.get('snapshot_date')}: {ov.get('kpis', {}).get('active_incidents_count', 0)} active incident(s), ₹{ov.get('kpis', {}).get('revenue_at_risk_inr', 0):,.0f} revenue at risk.",
            },
        }]
        return payload, evidence

    def _search_documents(self, args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        query = str(args.get("query") or "").strip()
        if not query:
            return {"matches": []}, []
        if self.evidence_store and getattr(self.evidence_store, "index", None):
            docs = self.evidence_store.search_text(query)
        else:
            docs = local_search(self.local_chunks, query)
        compact = [
            {
                "source_id": (d.get("metadata") or {}).get("source_id", d.get("id")),
                "score": round(float(d.get("score") or 0.0), 3),
                "excerpt": str((d.get("metadata") or {}).get("text") or "")[:500],
            }
            for d in docs
        ]
        return {"matches": compact}, docs
