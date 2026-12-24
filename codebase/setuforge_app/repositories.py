"""External data adapters for Supabase Postgres and Pinecone evidence search."""

import sqlite3
import uuid
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import Settings

logger = logging.getLogger(__name__)


class SupabaseRepository:
    """Small repository wrapper; SQL/business rules stay outside this adapter."""

    def __init__(self, settings: Settings) -> None:
        self.client = None
        self.trace_available = True
        key = settings.supabase_service_role_key or settings.supabase_key
        if settings.supabase_url and key:
            from supabase import create_client

            self.client = create_client(settings.supabase_url, key)

    def select(self, table: str, columns: str = "*") -> list[dict[str, Any]]:
        """Read rows from a table; fail clearly when Supabase is not configured."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table(table).select(columns).execute()
        return response.data or []

    def count(self, table: str, filters: dict[str, Any] | None = None) -> int:
        """Return a server-side row count for dashboard metrics."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        query = self.client.table(table).select("*", count="exact", head=True)
        for column, value in (filters or {}).items():
            query = query.eq(column, value)
        response = query.execute()
        return int(response.count or 0)

    def select_where(self, table: str, columns: str, filters: dict[str, Any] | None = None, limit: int = 25) -> list[dict[str, Any]]:
        """Read bounded rows for authenticated operational screens."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        query = self.client.table(table).select(columns)
        for column, value in (filters or {}).items():
            query = query.eq(column, value)
        return query.limit(limit).execute().data or []

    def approval_authority(self, fallback: float) -> float:
        """Read the admin-managed authority, falling back to environment config."""

        if self.client is None:
            return fallback
        rows = self.client.table("business_settings").select("numeric_value").eq(
            "setting_key", "extra_cost_authority_inr"
        ).limit(1).execute().data or []
        return float(rows[0]["numeric_value"]) if rows else fallback

    def update_approval_authority(self, value: float, actor_id: str) -> dict[str, Any]:
        """Persist an authority change and append an audit record."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        existing = self.client.table("business_settings").select("numeric_value").eq(
            "setting_key", "extra_cost_authority_inr"
        ).limit(1).execute().data or []
        old_value = existing[0].get("numeric_value") if existing else None
        row = self.client.table("business_settings").upsert({
            "setting_key": "extra_cost_authority_inr",
            "numeric_value": value,
            "updated_by": actor_id,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="setting_key").execute().data or []
        self.client.table("business_setting_audit").insert({
            "setting_key": "extra_cost_authority_inr",
            "old_numeric_value": old_value,
            "new_numeric_value": value,
            "changed_by": actor_id,
        }).execute()
        return row[0] if row else {"setting_key": "extra_cost_authority_inr", "numeric_value": value, "updated_by": actor_id}

    def create_disruption(self, incident: dict[str, Any]) -> dict[str, Any]:
        """Insert an admin-created disruption into the operational source table."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("disruptions").insert(incident).execute()
        return (response.data or [incident])[0]

    def incident_statuses(self) -> dict[str, dict[str, Any]]:
        """Return application-owned status rows keyed by source event ID."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        rows = self.client.table("incidents").select("incident_id,event_id,status,snapshot_date,created_at").execute().data or []
        return {row.get("event_id") or row.get("incident_id"): row for row in rows}

    def resolve_incident(self, incident_id: str, actor_id: str, snapshot_date: str) -> dict[str, Any]:
        """Mark an incident resolved without mutating the source disruption evidence."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("incidents").upsert({
            "incident_id": incident_id,
            "event_id": incident_id,
            "status": "RESOLVED",
            "snapshot_date": snapshot_date,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }, on_conflict="incident_id").execute()
        return (response.data or [{"incident_id": incident_id, "status": "RESOLVED", "resolved_by": actor_id}])[0]

    def create_conversation(self, user_id: str, title: str) -> dict[str, Any]:
        """Create an owned assistant conversation."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_conversations").insert({"user_id": user_id, "title": title}).execute()
        return (response.data or [{}])[0]

    def add_message(self, conversation_id: str, user_id: str, role: str, content: str, evidence: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Persist one assistant conversation message."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_messages").insert({"conversation_id": conversation_id, "user_id": user_id, "role": role, "content": content, "evidence": evidence or []}).execute()
        return (response.data or [{}])[0]

    def conversations(self, user_id: str) -> list[dict[str, Any]]:
        """List conversations belonging to one authenticated user."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        return self.client.table("assistant_conversations").select("*").eq("user_id", user_id).order("updated_at", desc=True).execute().data or []

    def messages(self, conversation_id: str, user_id: str) -> list[dict[str, Any]]:
        """Read messages only for the conversation owner."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        return self.client.table("assistant_messages").select("*").eq("conversation_id", conversation_id).eq("user_id", user_id).order("created_at").execute().data or []

    def approve_plan(self, plan_id: str, request: dict[str, Any], actor_id: str) -> dict[str, Any]:
        """Record an approval through the database transaction boundary."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.rpc("approve_plan", {
            "p_plan_id": plan_id, "p_plan_version": request["plan_version"],
            "p_actor_id": actor_id, "p_decision": request["decision"],
            "p_idempotency_key": request["idempotency_key"],
        }).execute()
        return response.data or {"plan_id": plan_id, "decision": request["decision"]}

    def persist_plan(self, incident_id: str, event_id: str, snapshot_date: str, plan: dict[str, Any], validation: dict[str, Any], actor_id: str) -> dict[str, Any]:
        """Persist a proposal and validation through the database transaction."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.rpc("persist_plan", {
            "p_incident_id": incident_id, "p_event_id": event_id,
            "p_snapshot_date": snapshot_date, "p_plan": plan,
            "p_validation": validation, "p_actor_id": actor_id,
        }).execute()
        return response.data or {"incident_id": incident_id, "plan_id": plan.get("plan_id")}

    def plan_incident(self, plan_id: str) -> str | None:
        """Resolve a persisted plan to its incident for downstream notifications."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        rows = self.client.table("plans").select("incident_id").eq("plan_id", plan_id).limit(1).execute().data or []
        return rows[0].get("incident_id") if rows else None

    def next_plan_version(self, incident_id: str) -> int:
        """Return the next immutable version number for an incident's plans."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        rows = self.client.table("plans").select("version").eq("incident_id", incident_id).order("version", desc=True).limit(1).execute().data or []
        return int(rows[0].get("version", 0)) + 1 if rows else 1

    def enqueue_notifications(self, requests: list[dict[str, Any]]) -> int:
        """Insert idempotent notification outbox rows after approval."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        if not requests:
            return 0
        response = self.client.table("notifications").upsert(requests, on_conflict="idempotency_key", ignore_duplicates=True).execute()
        return len(response.data or [])

    def start_workflow_run(self, operation: str, incident_id: str | None, actor_id: str) -> str | None:
        """Create a durable workflow run and return its correlation ID."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        run_id = str(uuid.uuid4())
        try:
            self.client.table("workflow_runs").insert({"run_id": run_id, "operation": operation, "incident_id": incident_id, "actor_id": actor_id}).execute()
        except Exception as exc:
            # Observability must never block the operational workflow. The
            # migration can be applied later and tracing will resume then.
            self.trace_available = False
            logger.warning("workflow_trace_disabled reason=%s", type(exc).__name__)
            return None
        return run_id

    def append_workflow_trace(self, run_id: str, step_name: str, status: str, summary: dict[str, Any]) -> None:
        """Persist one redacted workflow stage summary."""

        if self.client is None or not self.trace_available:
            return
        try:
            self.client.table("workflow_trace_events").insert({"run_id": run_id, "step_name": step_name, "status": status, "summary": summary}).execute()
        except Exception as exc:
            logger.warning("workflow_trace_event_skipped run_id=%s step=%s reason=%s", run_id, step_name, type(exc).__name__)

    def finish_workflow_run(self, run_id: str, status: str, route: str | None = None, error_code: str | None = None) -> None:
        """Close a workflow run with its final route and safe error code."""

        if self.client is None or not self.trace_available:
            return
        try:
            self.client.table("workflow_runs").update({"status": status, "route": route, "error_code": error_code, "completed_at": datetime.now(timezone.utc).isoformat()}).eq("run_id", run_id).execute()
        except Exception as exc:
            logger.warning("workflow_trace_finish_skipped run_id=%s reason=%s", run_id, type(exc).__name__)

    def workflow_trace(self, run_id: str) -> dict[str, Any]:
        """Read one workflow contract and its ordered stage events."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        run = self.client.table("workflow_runs").select("*").eq("run_id", run_id).limit(1).execute().data or []
        events = self.client.table("workflow_trace_events").select("*").eq("run_id", run_id).order("created_at").execute().data or []
        return {"run": run[0] if run else None, "events": events}


class SupabaseOperationsRepository:
    """Deterministic operational queries backed exclusively by Supabase tables."""

    def __init__(self, repository: SupabaseRepository) -> None:
        self.repository = repository
        self._cache: dict[str, list[dict[str, Any]]] = {}

    def _table(self, name: str) -> list[dict[str, Any]]:
        if name not in self._cache:
            self._cache[name] = self.repository.select(name)
        return self._cache[name]

    def disruption(self, event_id: str) -> list[dict[str, Any]]:
        return [row for row in self._table("disruptions") if row.get("event_id") == event_id]

    def affected_components(self, event_id: str) -> list[str]:
        event = next(iter(self.disruption(event_id)), {})
        policies = [p for p in self._table("tariff_policies") if p.get("policy_id") == event.get("policy_id")]
        codes = {p.get("hs_code") for p in policies}
        return [c["component_id"] for c in self._table("components") if c.get("hs_code") in codes]

    def open_order_requirements(self, component_ids: list[str]) -> list[dict[str, Any]]:
        products = {p["product_id"]: p for p in self._table("products")}
        plants = {p["plant_id"]: p for p in self._table("plants")}
        customers = {c["customer_id"]: c for c in self._table("customers")}
        boms = self._table("bom")
        lines = self._table("sales_order_lines")
        result = []
        for order in self._table("sales_orders"):
            if order.get("status") != "OPEN": continue
            plant = plants.get(order.get("plant_id"), {})
            for line in [x for x in lines if x.get("order_id") == order.get("order_id")]:
                product = products.get(line.get("product_id"), {})
                for bom in [x for x in boms if x.get("product_id") == product.get("product_id") and x.get("component_id") in component_ids]:
                    result.append({**order, "customer_priority": customers.get(order.get("customer_id"), {}).get("priority", "UNCLASSIFIED"), "production_days": plant.get("production_days", 0), "product_id": product.get("product_id"), "quantity": line.get("quantity", 0), "component_id": bom.get("component_id"), "required_pieces": int(line.get("quantity", 0))*int(bom.get("pieces_per_product", 0))})
        return sorted(result, key=lambda x: (x.get("due_date", ""), x.get("order_id", "")))

    def inventory(self, component_ids: list[str]) -> list[dict[str, Any]]:
        return [{**row, "available_pieces": int(row.get("on_hand_pieces", 0))-int(row.get("reserved_elsewhere_pieces", 0))-int(row.get("quarantine_pieces", 0))} for row in self._table("inventory") if row.get("component_id") in component_ids]

    def confirmed_inbound(self, component_ids: list[str]) -> list[dict[str, Any]]:
        return sorted([row for row in self._table("inbound_shipments") if row.get("component_id") in component_ids and row.get("status") == "CONFIRMED"], key=lambda x: (x.get("expected_arrival_date", ""), x.get("inbound_id", "")))

    def candidate_offers(self, event_id: str, component_ids: list[str]) -> list[dict[str, Any]]:
        suppliers = {x["supplier_id"]: x for x in self._table("suppliers")}
        components = {x["component_id"]: x for x in self._table("components")}
        qualifications = self._table("qualifications")
        capacities = self._table("supplier_capacity")
        fx = self._table("fx_rates")
        event = next(iter(self.disruption(event_id)), {})
        policies = self._table("tariff_policies")
        result = []
        for offer in [x for x in self._table("supplier_offers") if x.get("component_id") in component_ids]:
            supplier = suppliers.get(offer.get("supplier_id"), {})
            qualification = next((q for q in qualifications if q.get("supplier_id") == offer.get("supplier_id") and q.get("component_id") == offer.get("component_id") and q.get("plant_id") == offer.get("plant_id")), {})
            capacity = sum(int(c.get("spare_pieces", 0)) for c in capacities if c.get("supplier_id") == offer.get("supplier_id") and c.get("window_start", "") <= offer.get("expected_arrival_date", "") <= c.get("window_end", ""))
            rate = next((f.get("rate") for f in fx if f.get("from_currency") == offer.get("currency") and f.get("to_currency") == "INR"), None)
            component = components.get(offer.get("component_id"), {})
            supplier_country = supplier.get("country_code", supplier.get("origin_country"))
            policy = next((p for p in policies if p.get("policy_id") == event.get("policy_id") and p.get("hs_code") == component.get("hs_code") and p.get("origin_country") == supplier_country), {})
            valid_until = qualification.get("valid_until") or "9999-12-31"
            result.append({**offer, "supplier_active": bool(supplier.get("active", True)), "supplier_capacity_pieces": capacity, "qualification_valid": qualification.get("status") == "APPROVED" and qualification.get("valid_from", "") <= offer.get("expected_arrival_date", "") <= valid_until, "fx_rate": rate, "tariff_rate": policy.get("rate", 0)})
        return sorted(result, key=lambda x: (x.get("component_id", ""), x.get("expected_arrival_date", ""), float(x.get("price_per_quote_unit", 0))))


class SQLiteOperationsRepository:
    """Read-only adapter for the supplied reproducible SQLite snapshot."""

    def __init__(self, database_path: str) -> None:
        self.database_path = Path(database_path)

    def _connect(self) -> sqlite3.Connection:
        """Open a short-lived read-only connection for one calculation."""

        if not self.database_path.exists():
            raise FileNotFoundError(f"SQLite snapshot not found: {self.database_path}")
        # Escape characters such as ``#`` in Windows temporary paths before
        # passing the filename through SQLite's URI parser.
        encoded_path = quote(str(self.database_path.resolve()), safe="/:\\")
        connection = sqlite3.connect(f"file:{encoded_path}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        return connection

    def rows(self, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        """Return query rows as ordinary dictionaries."""

        connection = self._connect()
        try:
            return [dict(row) for row in connection.execute(sql, params).fetchall()]
        finally:
            connection.close()

    def affected_components(self, event_id: str) -> list[str]:
        """Return components covered by the event's tariff policy."""

        rows = self.rows(
            """select distinct c.component_id
               from disruptions d
               join tariff_policies p on p.policy_id=d.policy_id
               join components c on c.hs_code=p.hs_code
               where d.event_id=?""",
            (event_id,),
        )
        return [row["component_id"] for row in rows]

    def disruption(self, event_id: str) -> list[dict[str, Any]]:
        """Return the event record and its policy evidence."""

        return self.rows("select * from disruptions where event_id=?", (event_id,))

    def open_order_requirements(self, component_ids: list[str]) -> list[dict[str, Any]]:
        """Expand open orders through the BOM into order/component requirements."""

        if not component_ids:
            return []
        placeholders = ",".join("?" for _ in component_ids)
        return self.rows(
            f"""select o.order_id,o.plant_id,o.due_date,pl.production_days,
                       l.product_id,l.quantity,b.component_id,
                       l.quantity*b.pieces_per_product as required_pieces
                from sales_orders o
                join sales_order_lines l using(order_id)
                join products p using(product_id)
                join plants pl using(plant_id)
                join bom b using(product_id)
                where o.status='OPEN' and b.component_id in ({placeholders})
                order by o.due_date,o.order_id""",
            tuple(component_ids),
        )

    def inventory(self, component_ids: list[str]) -> list[dict[str, Any]]:
        """Return usable stock by plant and component."""

        if not component_ids:
            return []
        placeholders = ",".join("?" for _ in component_ids)
        return self.rows(
            f"""select plant_id,component_id,
                       on_hand_pieces-reserved_elsewhere_pieces-quarantine_pieces as available_pieces
                from inventory where component_id in ({placeholders})""",
            tuple(component_ids),
        )

    def confirmed_inbound(self, component_ids: list[str]) -> list[dict[str, Any]]:
        """Return confirmed inbound supply ordered by arrival date."""

        if not component_ids:
            return []
        placeholders = ",".join("?" for _ in component_ids)
        return self.rows(
            f"""select plant_id,component_id,quantity_pieces,expected_arrival_date,inbound_id
                from inbound_shipments
                where status='CONFIRMED' and component_id in ({placeholders})
                order by expected_arrival_date,inbound_id""",
            tuple(component_ids),
        )

    def candidate_offers(self, event_id: str, component_ids: list[str]) -> list[dict[str, Any]]:
        """Return current offers with qualification, capacity, FX and tariff context."""

        if not component_ids:
            return []
        placeholders = ",".join("?" for _ in component_ids)
        return self.rows(
            f"""select o.*,s.active as supplier_active,
                       coalesce(sum(sc.spare_pieces),0) as supplier_capacity_pieces,
                       case when q.status='APPROVED'
                              and q.valid_from <= o.expected_arrival_date
                              and (q.valid_until is null or q.valid_until >= o.expected_arrival_date)
                            then 1 else 0 end as qualification_valid,
                       coalesce(f.rate, case when o.currency='INR' then 1.0 end) as fx_rate,
                       coalesce(tp.rate,0) as tariff_rate
                from supplier_offers o
                join suppliers s on s.supplier_id=o.supplier_id
                left join supplier_capacity sc on sc.supplier_id=o.supplier_id
                    and sc.window_start <= o.expected_arrival_date
                    and sc.window_end >= o.expected_arrival_date
                left join qualifications q on q.supplier_id=o.supplier_id
                    and q.component_id=o.component_id and q.plant_id=o.plant_id
                left join fx_rates f on f.from_currency=o.currency and f.to_currency='INR'
                    and f.valid_on=(select max(valid_on) from fx_rates where from_currency=o.currency and to_currency='INR')
                left join disruptions d on d.event_id=?
                left join tariff_policies tp on tp.policy_id=d.policy_id
                    and tp.hs_code=(select hs_code from components where component_id=o.component_id)
                    and tp.origin_country=(select country_code from suppliers where supplier_id=o.supplier_id)
                where o.component_id in ({placeholders})
                group by o.offer_id
                order by o.component_id,o.expected_arrival_date,o.price_per_quote_unit""",
            (event_id, *component_ids),
        )

    def count(self, table: str, filters: dict[str, Any] | None = None) -> int:
        """Return a server-side row count without downloading the table."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        query = self.client.table(table).select("*", count="exact", head=True)
        for column, value in (filters or {}).items():
            query = query.eq(column, value)
        response = query.execute()
        return int(response.count or 0)

    def select_where(self, table: str, columns: str, filters: dict[str, Any] | None = None, limit: int = 25) -> list[dict[str, Any]]:
        """Read a bounded set of rows for the live operations screens."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        query = self.client.table(table).select(columns)
        for column, value in (filters or {}).items():
            query = query.eq(column, value)
        response = query.limit(limit).execute()
        return response.data or []

    def create_conversation(self, user_id: str, title: str) -> dict[str, Any]:
        """Create an owned assistant conversation."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_conversations").insert({"user_id": user_id, "title": title}).execute()
        return (response.data or [{}])[0]

    def add_message(self, conversation_id: str, user_id: str, role: str, content: str, evidence: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Persist one user or assistant message under its owner."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_messages").insert({
            "conversation_id": conversation_id,
            "user_id": user_id,
            "role": role,
            "content": content,
            "evidence": evidence or [],
        }).execute()
        return (response.data or [{}])[0]

    def conversations(self, user_id: str) -> list[dict[str, Any]]:
        """List only conversations belonging to the authenticated user."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_conversations").select("*").eq("user_id", user_id).order("updated_at", desc=True).execute()
        return response.data or []

    def messages(self, conversation_id: str, user_id: str) -> list[dict[str, Any]]:
        """Read messages only when the conversation belongs to the caller."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_messages").select("*").eq("conversation_id", conversation_id).eq("user_id", user_id).order("created_at").execute()
        return response.data or []

    def approve_plan(self, plan_id: str, request: dict[str, Any], actor_id: str) -> dict[str, Any]:
        """Record a decision through the database transaction/RPC boundary."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.rpc("approve_plan", {
            "p_plan_id": plan_id, "p_plan_version": request["plan_version"],
            "p_actor_id": actor_id, "p_decision": request["decision"],
            "p_idempotency_key": request["idempotency_key"],
        }).execute()
        return response.data or {"plan_id": plan_id, "decision": request["decision"]}

    def persist_plan(self, incident_id: str, event_id: str, snapshot_date: str, plan: dict[str, Any], validation: dict[str, Any], actor_id: str) -> dict[str, Any]:
        """Persist one proposal and its validation through a database transaction."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.rpc("persist_plan", {
            "p_incident_id": incident_id, "p_event_id": event_id,
            "p_snapshot_date": snapshot_date, "p_plan": plan,
            "p_validation": validation, "p_actor_id": actor_id,
        }).execute()
        return response.data or {"incident_id": incident_id, "plan_id": plan.get("plan_id")}

    def enqueue_notifications(self, requests: list[dict[str, Any]]) -> int:
        """Insert outbox rows idempotently after an approved plan."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        if not requests:
            return 0
        response = self.client.table("notifications").upsert(requests, on_conflict="idempotency_key", ignore_duplicates=True).execute()
        return len(response.data or [])

    def pending_notifications(self, limit: int = 50) -> list[dict[str, Any]]:
        """Read a bounded pending/retry batch for the worker."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        now = datetime.now(timezone.utc).isoformat()
        response = self.client.table("notifications").select("*").in_("status", ["PENDING", "RETRY"]).lte("next_attempt_at", now).order("updated_at").limit(limit).execute()
        return response.data or []

    def mark_notification_sent(self, notification_id: int, provider_id: str) -> None:
        """Mark delivery complete; repeated calls are harmless."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        self.client.table("notifications").update({"status": "SENT", "provider_request_id": provider_id}).eq("notification_id", notification_id).execute()

    def mark_notification_retry(self, notification_id: int, error: str, attempts: int, delay_seconds: int) -> None:
        """Persist a retryable provider failure and its next-attempt time."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        next_attempt = datetime.now(timezone.utc).timestamp() + delay_seconds
        self.client.table("notifications").update({"status": "RETRY", "last_error": error, "attempts": attempts, "next_attempt_at": datetime.fromtimestamp(next_attempt, timezone.utc).isoformat()}).eq("notification_id", notification_id).execute()

    def mark_notification_failed(self, notification_id: int, error: str, attempts: int) -> None:
        """Persist terminal failure for operator review."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        self.client.table("notifications").update({"status": "FAILED", "last_error": error, "attempts": attempts}).eq("notification_id", notification_id).execute()


class PineconeEvidenceStore:
    """Retriever boundary for document snippets used by the assistant."""

    def __init__(self, settings: Settings) -> None:
        self.index = None
        self.dimension = settings.pinecone_dimension
        self.namespace = settings.pinecone_namespace
        if settings.pinecone_api_key:
            try:
                from pinecone import Pinecone

                # ``index()`` exposes the 2026 Documents API; ``Index()`` exposes
                # the legacy vectors/records APIs and is rejected by document indexes.
                self.index = Pinecone(api_key=settings.pinecone_api_key).index(settings.pinecone_index_name)
            except Exception:
                # Provider/DNS failures must not prevent local startup; retrieval
                # falls back to the copied document corpus.
                self.index = None

    def search(self, vector: list[float], top_k: int = 5) -> list[dict[str, Any]]:
        """Return metadata for the most relevant indexed evidence snippets."""

        if self.index is None:
            return []
        result = self.index.query(vector=vector, top_k=top_k, include_metadata=True, namespace=self.namespace)
        return [match.to_dict() for match in result.matches]

    def search_text(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """Search a Pinecone document-schema index using its integrated text field."""

        if self.index is None:
            return []
        result = self.index.documents.search(
            namespace=self.namespace, score_by=[{"type": "text", "query": query, "fields": ["chunk_text"]}],
            top_k=top_k, include_fields=["chunk_text", "source_id", "path", "offset"],
        )
        payload = result.to_dict() if hasattr(result, "to_dict") else result
        hits = payload.get("matches", []) if isinstance(payload, dict) else []
        return [
            {"id": hit.get("_id", hit.get("id")), "score": hit.get("_score", hit.get("score", 0)),
             "metadata": {key: value for key, value in hit.items() if key not in {"_id", "id", "_score"}}}
            for hit in hits
        ]

    def upsert(self, vectors: list[dict[str, Any]]) -> int:
        """Upsert prepared vectors and return the number accepted by Pinecone."""

        if self.index is None:
            return 0
        self.index.upsert(vectors=vectors, namespace=self.namespace)
        return len(vectors)

    def upsert_documents(self, records: list[dict[str, Any]]) -> int:
        """Upsert records into Pinecone's document-schema API."""

        if self.index is None:
            return 0
        self.index.documents.upsert(documents=records, namespace=self.namespace)
        return len(records)

