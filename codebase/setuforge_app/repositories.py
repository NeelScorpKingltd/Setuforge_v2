"""External data adapters for Supabase Postgres and Pinecone evidence search."""

import logging
import sqlite3
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .config import Settings
from .rules import effective_tariff_rate, resolve_fx_rate

logger = logging.getLogger(__name__)


class SupabaseRepository:
    """Small repository wrapper; SQL/business rules stay outside this adapter."""

    def __init__(self, settings: Settings) -> None:
        self.client = None
        self.trace_available = True
        self._has_service_role = bool(settings.supabase_service_role_key.strip())
        key = settings.supabase_service_role_key or settings.supabase_key
        if settings.supabase_url and key:
            from supabase import create_client

            self.client = create_client(settings.supabase_url, key)

    _ALLOWED_ROLES = frozenset({"ADMIN", "ANALYST", "APPROVER", "VIEWER"})

    @classmethod
    def _normalize_auth_role(cls, value: object) -> str:
        role = str(value or "VIEWER").upper()
        return role if role in cls._ALLOWED_ROLES else "VIEWER"

    @classmethod
    def _serialize_auth_user(cls, user: Any) -> dict[str, Any]:
        metadata = getattr(user, "app_metadata", None) or {}
        created = getattr(user, "created_at", None)
        created_at = created.isoformat() if hasattr(created, "isoformat") else str(created or "")
        return {
            "user_id": str(getattr(user, "id", "")),
            "email": str(getattr(user, "email", "") or ""),
            "role": cls._normalize_auth_role(metadata.get("role", "VIEWER")),
            "email_confirmed": bool(getattr(user, "email_confirmed_at", None)),
            "created_at": created_at,
        }

    def _require_auth_admin(self) -> None:
        if self.client is None or not self._has_service_role:
            raise RuntimeError("Supabase service-role key is required for user management")

    def list_auth_users(self, page: int = 1, per_page: int = 50) -> list[dict[str, Any]]:
        """List Supabase Auth users with normalized server-side roles."""

        self._require_auth_admin()
        users = self.client.auth.admin.list_users(page=page, per_page=per_page)
        return [self._serialize_auth_user(user) for user in users]

    def create_auth_user(self, email: str, password: str, role: str, email_confirm: bool = True) -> dict[str, Any]:
        """Create a Supabase Auth user with an explicit app_metadata role."""

        self._require_auth_admin()
        normalized_role = role.upper()
        if normalized_role not in self._ALLOWED_ROLES:
            raise ValueError(f"Unsupported role: {role}")
        response = self.client.auth.admin.create_user({
            "email": email.strip(),
            "password": password,
            "email_confirm": email_confirm,
            "app_metadata": {"role": normalized_role},
        })
        return self._serialize_auth_user(response.user)

    def update_auth_user_role(self, user_id: str, role: str) -> dict[str, Any]:
        """Update a user's app_metadata role while preserving existing metadata."""

        self._require_auth_admin()
        normalized_role = role.upper()
        if normalized_role not in self._ALLOWED_ROLES:
            raise ValueError(f"Unsupported role: {role}")
        existing = self.client.auth.admin.get_user_by_id(user_id)
        existing_metadata = getattr(existing.user, "app_metadata", None) or {}
        merged_metadata = {**existing_metadata, "role": normalized_role}
        response = self.client.auth.admin.update_user_by_id(user_id, {"app_metadata": merged_metadata})
        return self._serialize_auth_user(response.user)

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

    def upsert_fx_rate(
        self, from_currency: str, rate: float, valid_on: str, source_doc_id: str
    ) -> dict[str, Any]:
        """Insert or update one authorized FX rate row in public.fx_rates."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        curr = from_currency.strip().upper()
        valid_date = valid_on.strip()[:10]
        rate_id = f"FX-{curr}" if curr == "INR" else f"FX-{curr}-{valid_date}"
        payload = {
            "rate_id": rate_id,
            "from_currency": curr,
            "to_currency": "INR",
            "rate": float(rate),
            "valid_on": valid_date,
            "source_doc_id": source_doc_id.strip() or "ADMIN_FX",
        }
        response = self.client.table("fx_rates").upsert(payload, on_conflict="rate_id").execute()
        return (response.data or [payload])[0]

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

    def delete_conversation(self, conversation_id: str, user_id: str) -> bool:
        """Delete a conversation scoped strictly to its authenticated owner."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = (
            self.client.table("assistant_conversations")
            .delete()
            .eq("conversation_id", conversation_id)
            .eq("user_id", user_id)
            .execute()
        )
        return bool(response.data)

    def record_assistant_usage(
        self,
        user_role: str,
        question: str,
        model_name: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        latency_ms: int = 0,
        estimated_cost_inr: float = 0.0,
    ) -> None:
        """Persist assistant token, latency, and cost telemetry without blocking responses."""

        if self.client is None:
            return
        try:
            self.client.table("assistant_usage").insert({
                "user_role": user_role,
                "question": question[:500],
                "model_name": model_name,
                "input_tokens": int(input_tokens),
                "output_tokens": int(output_tokens),
                "latency_ms": int(latency_ms),
                "estimated_cost_inr": round(float(estimated_cost_inr), 6),
            }).execute()
        except Exception as exc:
            logger.warning("assistant_usage_write_skipped reason=%s", type(exc).__name__)

    def approve_plan(self, plan_id: str, request: dict[str, Any], actor_id: str) -> dict[str, Any]:
        """Record an approval through the database transaction boundary."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.rpc("approve_plan", {
            "p_plan_id": plan_id, "p_plan_version": request["plan_version"],
            "p_actor_id": actor_id, "p_decision": request["decision"],
            "p_idempotency_key": request["idempotency_key"],
            "p_allow_authority_override": bool(request.get("override_authority", False)),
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

    def latest_incident_plans(self, incident_id: str, limit: int = 8) -> list[dict[str, Any]]:
        """Return recent persisted plans with allocations and validation summaries.

        Always includes the incident's latest ``APPROVED`` plan even if newer
        draft revisions pushed it outside ``limit``.
        """

        if self.client is None:
            return []
        select_cols = (
            "plan_id,incident_id,version,status,strategy,candidate_cost_inr,extra_cost_inr,"
            "created_by,submitted_by,submitted_by_email,submitted_at,submission_note,decision_note,created_at"
        )
        plans = (
            self.client.table("plans")
            .select(select_cols)
            .eq("incident_id", incident_id)
            .order("version", desc=True)
            .limit(limit)
            .execute()
            .data
            or []
        )
        if not any(str(p.get("status") or "").upper() == "APPROVED" for p in plans):
            approved_rows = (
                self.client.table("plans")
                .select(select_cols)
                .eq("incident_id", incident_id)
                .eq("status", "APPROVED")
                .order("version", desc=True)
                .limit(1)
                .execute()
                .data
                or []
            )
            if approved_rows:
                plans = [approved_rows[0], *plans]
        return self._attach_plan_details(plans)

    def incident_notification_summary(self, plan_ids: list[str]) -> dict[str, int]:
        """Return notification counts keeping accepted, delivered, and acknowledged distinct."""

        summary = {"pending": 0, "accepted": 0, "delivered": 0, "acknowledged": 0, "failed": 0, "sent": 0}
        if self.client is None or not plan_ids:
            return summary
        try:
            rows = (
                self.client.table("notifications")
                .select("status")
                .in_("plan_id", plan_ids)
                .execute()
                .data
                or []
            )
        except Exception:  # notification counts must never block plan review
            return summary
        for row in rows:
            st = str(row.get("status") or "").upper()
            if st in {"ACCEPTED", "SENT"}:
                summary["accepted"] += 1
                summary["sent"] += 1
            elif st == "DELIVERED":
                summary["delivered"] += 1
                summary["sent"] += 1
            elif st == "ACKNOWLEDGED":
                summary["acknowledged"] += 1
                summary["sent"] += 1
            elif st == "FAILED":
                summary["failed"] += 1
            elif st in {"PENDING", "RETRY"}:
                summary["pending"] += 1
        return summary

    def list_all_plans_with_details(self, limit: int = 60) -> list[dict[str, Any]]:
        """Return recent persisted plans across all incidents for the approval queue."""

        if self.client is None:
            return []
        plans = (
            self.client.table("plans")
            .select("plan_id,incident_id,version,status,strategy,candidate_cost_inr,extra_cost_inr,created_by,submitted_by,submitted_by_email,submitted_at,submission_note,decision_note,created_at")
            .order("created_at", desc=True)
            .limit(limit)
            .execute()
            .data
            or []
        )
        return self._attach_plan_details(plans)

    def _attach_plan_details(self, plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Hydrate allocation and validation rows onto a list of plan headers."""

        if not plans:
            return []
        plan_ids = [row["plan_id"] for row in plans]
        allocations_rows = (
            self.client.table("plan_allocations")
            .select("plan_id,offer_id,component_id,supplier_id,quantity_pieces")
            .in_("plan_id", plan_ids)
            .execute()
            .data
            or []
        )
        validations_rows = (
            self.client.table("plan_validations")
            .select("plan_id,rule_code,passed,message,checked_at")
            .in_("plan_id", plan_ids)
            .execute()
            .data
            or []
        )
        allocs_by_plan: dict[str, list[dict[str, Any]]] = {}
        for row in allocations_rows:
            allocs_by_plan.setdefault(row["plan_id"], []).append(row)
        vals_by_plan: dict[str, list[dict[str, Any]]] = {}
        for row in validations_rows:
            vals_by_plan.setdefault(row["plan_id"], []).append(row)
        approvals_by_plan: dict[str, dict[str, Any]] = {}
        try:
            approval_rows = (
                self.client.table("approvals")
                .select("plan_id,actor_id,decision,decided_at")
                .in_("plan_id", plan_ids)
                .eq("decision", "APPROVE")
                .execute()
                .data
                or []
            )
            for row in approval_rows:
                approvals_by_plan[row["plan_id"]] = row
        except Exception:
            approvals_by_plan = {}

        enriched: list[dict[str, Any]] = []
        for plan in plans:
            pid = plan["plan_id"]
            val_rows = vals_by_plan.get(pid, [])
            errors = [v["message"] for v in val_rows if v.get("passed") is False]
            warnings = [v["message"] for v in val_rows if v.get("passed") is True]
            status_val = (
                "VALID"
                if plan.get("status") in {"VALIDATED", "PENDING_APPROVAL", "APPROVED"} and not errors
                else ("INVALID" if errors else plan.get("status", "PROPOSED"))
            )
            approval = approvals_by_plan.get(pid)
            enriched.append({
                **plan,
                "approved_by": approval.get("actor_id") if approval else plan.get("approved_by"),
                "approved_at": approval.get("decided_at") if approval else plan.get("approved_at"),
                "allocations": allocs_by_plan.get(pid, []),
                "validation": {
                    "status": status_val,
                    "errors": errors,
                    "warnings": warnings,
                },
            })
        return enriched

    def submit_plan_for_approval(self, plan_id: str, actor_id: str, actor_email: str, note: str = "") -> dict[str, Any]:
        """Promote one draft or validated plan into PENDING_APPROVAL for approver review."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        rows = self.client.table("plans").select("plan_id,incident_id,status,version").eq("plan_id", plan_id).limit(1).execute().data or []
        if not rows:
            raise ValueError("Plan was not found")
        current_status = str(rows[0].get("status") or "").upper()
        if current_status not in {"PROPOSED", "VALIDATED", "REPLAN_REQUESTED"}:
            raise ValueError(f"Plan in status {current_status} cannot be submitted for approval")
        now = datetime.now(timezone.utc).isoformat()
        response = (
            self.client.table("plans")
            .update({
                "status": "PENDING_APPROVAL",
                "submitted_by": actor_id,
                "submitted_by_email": actor_email,
                "submitted_at": now,
                "submission_note": note,
            })
            .eq("plan_id", plan_id)
            .execute()
        )
        incident_id = rows[0].get("incident_id")
        if incident_id:
            try:
                inc_rows = (
                    self.client.table("incidents")
                    .select("status")
                    .eq("incident_id", incident_id)
                    .limit(1)
                    .execute()
                    .data
                    or []
                )
                inc_status = str(inc_rows[0].get("status") or "OPEN").upper() if inc_rows else "OPEN"
                if inc_status in {"OPEN", "INVESTIGATED"}:
                    self.client.table("incidents").update({"status": "PENDING_APPROVAL"}).eq("incident_id", incident_id).execute()
            except Exception:
                logger.exception("incident_status_pending_update_failed incident_id=%s", incident_id)
        return (response.data or [{"plan_id": plan_id, "status": "PENDING_APPROVAL", "submitted_at": now}])[0]

    def request_plan_replan(self, plan_id: str, actor_id: str, note: str) -> dict[str, Any]:
        """Send a submitted plan back to analysts with feedback."""

        del actor_id
        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        rows = self.client.table("plans").select("plan_id,status").eq("plan_id", plan_id).limit(1).execute().data or []
        if not rows:
            raise ValueError("Plan was not found")
        current_status = str(rows[0].get("status") or "").upper()
        if current_status in {"APPROVED", "REJECTED"}:
            raise ValueError(f"Committed plan in status {current_status} cannot be sent for re-plan")
        response = (
            self.client.table("plans")
            .update({"status": "REPLAN_REQUESTED", "decision_note": note})
            .eq("plan_id", plan_id)
            .execute()
        )
        return (response.data or [{"plan_id": plan_id, "status": "REPLAN_REQUESTED", "decision_note": note}])[0]

    def record_plan_decision_note(self, plan_id: str, note: str) -> None:
        """Persist an optional approver audit note alongside the plan record."""

        if self.client is None or not note.strip():
            return
        self.client.table("plans").update({"decision_note": note.strip()}).eq("plan_id", plan_id).execute()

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

    def pending_notifications(self, limit: int = 50) -> list[dict[str, Any]]:
        """Read a bounded pending/retry batch for the notification worker."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        now = datetime.now(timezone.utc).isoformat()
        response = (
            self.client.table("notifications")
            .select("*")
            .in_("status", ["PENDING", "RETRY"])
            .lte("next_attempt_at", now)
            .order("updated_at")
            .limit(limit)
            .execute()
        )
        return response.data or []

    def mark_notification_sent(self, notification_id: int, provider_id: str) -> None:
        """Mark provider API acceptance (does not imply recipient delivery or read)."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        now = datetime.now(timezone.utc).isoformat()
        self.client.table("notifications").update(
            {
                "status": "ACCEPTED",
                "provider_request_id": provider_id,
                "provider_accepted_at": now,
                "updated_at": now,
            }
        ).eq("notification_id", notification_id).execute()

    mark_notification_accepted = mark_notification_sent

    def mark_notification_delivered(self, notification_id: int) -> None:
        """Record confirmed delivery from the notification provider or webhook."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        now = datetime.now(timezone.utc).isoformat()
        self.client.table("notifications").update(
            {
                "status": "DELIVERED",
                "delivered_at": now,
                "updated_at": now,
            }
        ).eq("notification_id", notification_id).execute()

    def mark_notification_acknowledged(self, notification_id: int) -> None:
        """Record confirmed recipient read or acknowledgement."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        now = datetime.now(timezone.utc).isoformat()
        self.client.table("notifications").update(
            {
                "status": "ACKNOWLEDGED",
                "acknowledged_at": now,
                "updated_at": now,
            }
        ).eq("notification_id", notification_id).execute()

    def mark_notification_retry(
        self, notification_id: int, error: str, attempts: int, delay_seconds: int
    ) -> None:
        """Persist a retryable provider failure and its next-attempt time."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        now = datetime.now(timezone.utc)
        next_attempt = datetime.fromtimestamp(
            now.timestamp() + delay_seconds, timezone.utc
        ).isoformat()
        self.client.table("notifications").update(
            {
                "status": "RETRY",
                "last_error": error,
                "attempts": attempts,
                "next_attempt_at": next_attempt,
                "updated_at": now.isoformat(),
            }
        ).eq("notification_id", notification_id).execute()

    def mark_notification_failed(
        self, notification_id: int, error: str, attempts: int
    ) -> None:
        """Persist terminal failure for operator review."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        self.client.table("notifications").update(
            {
                "status": "FAILED",
                "last_error": error,
                "attempts": attempts,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("notification_id", notification_id).execute()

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


_OPS_REQUEST_CACHE: ContextVar[dict[int, dict[str, list[dict[str, Any]]]] | None] = ContextVar(
    "setuforge_ops_request_cache", default=None
)


class SupabaseOperationsRepository:
    """Deterministic operational queries backed exclusively by Supabase tables."""

    def __init__(self, repository: SupabaseRepository) -> None:
        self.repository = repository

    @classmethod
    @contextmanager
    def request_cache(cls) -> Iterator[None]:
        """Cache repeated table reads only for the lifetime of one request/task."""

        token = _OPS_REQUEST_CACHE.set({})
        try:
            yield
        finally:
            _OPS_REQUEST_CACHE.reset(token)

    def _table(self, name: str) -> list[dict[str, Any]]:
        scoped = _OPS_REQUEST_CACHE.get()
        if scoped is None:
            return self.repository.select(name)
        repo_cache = scoped.setdefault(id(self), {})
        if name not in repo_cache:
            repo_cache[name] = self.repository.select(name)
        return repo_cache[name]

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

    def candidate_offers(
        self, event_id: str, component_ids: list[str], snapshot_date: str = "2026-11-02"
    ) -> list[dict[str, Any]]:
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
            arrival = str(offer.get("expected_arrival_date") or "")
            qualification_valid = any(
                q.get("supplier_id") == offer.get("supplier_id")
                and q.get("component_id") == offer.get("component_id")
                and q.get("plant_id") == offer.get("plant_id")
                and q.get("status") == "APPROVED"
                and str(q.get("valid_from") or "") <= arrival <= str(q.get("valid_until") or "9999-12-31")
                for q in qualifications
            )
            matching_caps = [
                c
                for c in capacities
                if c.get("supplier_id") == offer.get("supplier_id")
                and str(c.get("window_start") or "") <= arrival <= str(c.get("window_end") or "")
            ]
            capacity = sum(int(c.get("spare_pieces", 0)) for c in matching_caps)
            capacity_as_of = min((str(c.get("as_of")) for c in matching_caps if c.get("as_of")), default=None)
            rate = resolve_fx_rate(offer.get("currency"), fx, snapshot_date)
            component = components.get(offer.get("component_id"), {})
            supplier_country = supplier.get("country_code", supplier.get("origin_country"))
            policy = next((p for p in policies if p.get("policy_id") == event.get("policy_id") and p.get("hs_code") == component.get("hs_code") and p.get("origin_country") == supplier_country), {})
            import_date = str(offer.get("import_date") or offer.get("expected_arrival_date") or "")[:10]
            tariff_rate = effective_tariff_rate(import_date, policy)
            result.append({**offer, "supplier_active": bool(supplier.get("active", True)), "supplier_capacity_pieces": capacity, "capacity_as_of": capacity_as_of, "qualification_valid": qualification_valid, "fx_rate": rate, "tariff_rate": tariff_rate})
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

    def candidate_offers(
        self, event_id: str, component_ids: list[str], snapshot_date: str = "2026-11-02"
    ) -> list[dict[str, Any]]:
        """Return current offers with qualification, capacity, FX and tariff context."""

        if not component_ids:
            return []
        placeholders = ",".join("?" for _ in component_ids)
        return self.rows(
            f"""select o.*,s.active as supplier_active,
                       (select coalesce(sum(sc.spare_pieces),0)
                        from supplier_capacity sc
                        where sc.supplier_id=o.supplier_id
                          and sc.window_start <= o.expected_arrival_date
                          and sc.window_end >= o.expected_arrival_date) as supplier_capacity_pieces,
                       (select min(sc.as_of)
                        from supplier_capacity sc
                        where sc.supplier_id=o.supplier_id
                          and sc.window_start <= o.expected_arrival_date
                          and sc.window_end >= o.expected_arrival_date) as capacity_as_of,
                       case when exists (
                            select 1 from qualifications q
                            where q.supplier_id=o.supplier_id
                              and q.component_id=o.component_id
                              and q.plant_id=o.plant_id
                              and q.status='APPROVED'
                              and q.valid_from <= o.expected_arrival_date
                              and (q.valid_until is null or q.valid_until = '' or q.valid_until >= o.expected_arrival_date)
                       ) then 1 else 0 end as qualification_valid,
                       coalesce(f.rate, case when o.currency='INR' then 1.0 end) as fx_rate,
                       coalesce(tp.rate,0) as tariff_rate
                from supplier_offers o
                join suppliers s on s.supplier_id=o.supplier_id
                left join fx_rates f on f.from_currency=o.currency and f.to_currency='INR'
                    and substr(f.valid_on, 1, 10)=?
                left join disruptions d on d.event_id=?
                left join tariff_policies tp on tp.policy_id=d.policy_id
                    and tp.hs_code=(select hs_code from components where component_id=o.component_id)
                    and tp.origin_country=(select country_code from suppliers where supplier_id=o.supplier_id)
                    and (tp.effective_from is null or tp.effective_from = '' or coalesce(nullif(o.import_date, ''), o.expected_arrival_date) >= tp.effective_from)
                    and (tp.effective_until is null or tp.effective_until = '' or coalesce(nullif(o.import_date, ''), o.expected_arrival_date) <= tp.effective_until)
                where o.component_id in ({placeholders})
                group by o.offer_id
                order by o.component_id,o.expected_arrival_date,o.price_per_quote_unit""",
            (snapshot_date[:10], event_id, *component_ids),
        )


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

