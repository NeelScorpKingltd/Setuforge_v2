"""FastAPI entry point for the SetuForge MVP."""

import logging
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .auth import CurrentUser, get_current_user, require_roles
from .graph import build_assistant_graph
from .models import ApprovalRequest, AssistantRequest, AssistantResponse, AuthoritySettingsRequest, ConversationMessage, ConversationSummary, IncidentCreateRequest, IncidentResolutionRequest
from .notifications import NotificationWorker, TelegramNotificationSender, WebhookNotificationSender, build_outbox_requests
from .repositories import SupabaseOperationsRepository, SupabaseRepository
from .logging_config import configure_logging


configure_logging()
logger = logging.getLogger(__name__)
settings = Settings()
assistant_graph = build_assistant_graph(settings)
repository = SupabaseRepository(settings)
operations_repository = SupabaseOperationsRepository(repository)
app = FastAPI(title="SetuForge Electronics", version="0.1.0")


@app.middleware("http")
async def request_logging(request, call_next):
    """Log request completion and failures with a correlation identifier."""

    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
    request.state.request_id = request_id
    started = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        logger.exception("request_failed request_id=%s method=%s path=%s", request_id, request.method, request.url.path)
        raise
    elapsed_ms = (time.perf_counter() - started) * 1000
    response.headers["X-Request-ID"] = request_id
    logger.info("request_complete request_id=%s method=%s path=%s status=%s duration_ms=%.1f", request_id, request.method, request.url.path, response.status_code, elapsed_ms)
    return response


@app.exception_handler(Exception)
async def unhandled_exception(request: Request, exc: Exception) -> JSONResponse:
    """Return a safe error envelope while retaining the server traceback."""

    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    logger.exception("unhandled_exception request_id=%s path=%s", request_id, request.url.path)
    return JSONResponse(status_code=500, content={
        "error": "internal_error",
        "message": "The request could not be completed. Contact an administrator with the request ID.",
        "request_id": request_id,
    }, headers={"X-Request-ID": request_id})


@app.exception_handler(HTTPException)
async def handled_http_exception(request: Request, exc: HTTPException) -> JSONResponse:
    """Normalize expected API errors and attach the correlation ID."""

    request_id = getattr(request.state, "request_id", str(uuid.uuid4()))
    return JSONResponse(status_code=exc.status_code, content={
        "error": "request_failed",
        "message": str(exc.detail),
        "request_id": request_id,
    }, headers={"X-Request-ID": request_id})


@app.get("/health")
async def health() -> dict[str, str]:
    """Return a lightweight readiness response."""

    return {"status": "ok", "service": "setuforge"}


@app.get("/auth/config")
async def auth_config() -> dict[str, str]:
    """Return only browser-safe Supabase Auth configuration."""

    return {"supabase_url": settings.supabase_url, "supabase_key": settings.supabase_key}


@app.get("/auth/me")
async def auth_me(user: CurrentUser = Depends(get_current_user)) -> dict[str, str]:
    """Return the server-verified identity and role."""

    return {"user_id": user.user_id, "email": user.email, "role": user.role}


@app.get("/dashboard")
async def dashboard(user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return bounded live operational data for the authenticated UI."""

    del user  # The dependency is the authorization boundary; rows are server-side scoped.
    try:
        counts = {
            "open_orders": repository.count("sales_orders", {"status": "OPEN"}),
            "customers": repository.count("customers"),
            "suppliers": repository.count("suppliers"),
            "components": repository.count("components"),
            "inventory_rows": repository.count("inventory"),
            "disruptions": repository.count("disruptions"),
        }
        return {
            "snapshot_date": settings.business_snapshot_date,
            "counts": counts,
            "disruptions": repository.select_where(
                "disruptions", "event_id,event_type,title,effective_from,announced_at,policy_id", limit=10
            ),
            "open_orders": repository.select_where(
                "sales_orders", "order_id,customer_id,plant_id,due_date,status", {"status": "OPEN"}, limit=20
            ),
            "inventory": repository.select_where(
                "inventory", "plant_id,component_id,on_hand_pieces,reserved_elsewhere_pieces,quarantine_pieces,as_of", limit=20
            ),
            "supplier_offers": _supplier_offers_with_names(limit=20),
            "inbound_shipments": _inbound_shipments_with_names(limit=20),
        }
    except Exception as exc:
        logger.exception("dashboard_load_failed")
        raise HTTPException(status_code=503, detail="Live Supabase data is unavailable") from exc


def _supplier_offers_with_names(limit: int = 20) -> list[dict]:
    """Return supplier offers with a display name for the Live data screen."""

    suppliers = {row.get("supplier_id"): row.get("name", row.get("supplier_id")) for row in repository.select("suppliers")}
    rows = repository.select_where("supplier_offers", "offer_id,supplier_id,component_id,plant_id,mode,currency,price_per_quote_unit,moq_pieces,offer_cap_pieces,expected_arrival_date", limit=limit)
    return [{**row, "supplier_name": suppliers.get(row.get("supplier_id"), row.get("supplier_id", "—"))} for row in rows]


def _inbound_shipments_with_names(limit: int = 20) -> list[dict]:
    """Return confirmed/in-transit shipment rows with supplier display names."""

    suppliers = {row.get("supplier_id"): row.get("name", row.get("supplier_id")) for row in repository.select("suppliers")}
    rows = repository.select_where("inbound_shipments", "inbound_id,supplier_id,component_id,plant_id,quantity_pieces,expected_arrival_date,import_date,status,updated_at", limit=limit)
    return [{**row, "supplier_name": suppliers.get(row.get("supplier_id"), row.get("supplier_id", "—"))} for row in rows]


@app.post("/assistant/query", response_model=AssistantResponse)
async def assistant_query(request: AssistantRequest, user: CurrentUser = Depends(get_current_user)) -> AssistantResponse:
    """Answer a read-only question through the LangGraph workflow."""

    conversation_id = request.conversation_id
    try:
        if conversation_id is None:
            conversation = repository.create_conversation(user.user_id, request.question[:80])
            conversation_id = str(conversation["conversation_id"])
        repository.add_message(conversation_id, user.user_id, "user", request.question)
        result = await assistant_graph.ainvoke(
            {"operation": "QUESTION", "question": request.question, "user_role": user.role}
        )
        answer = result.get("answer", "No answer generated.")
        evidence = result.get("evidence", [])
        repository.add_message(conversation_id, user.user_id, "assistant", answer, evidence)
    except Exception as exc:
        logger.exception("assistant_query_failed user_id=%s conversation_id=%s", user.user_id, conversation_id)
        raise HTTPException(status_code=503, detail="Conversation storage or assistant provider is unavailable") from exc
    return AssistantResponse(
        answer=answer,
        evidence=evidence,
        model_used=settings.openchat_model,
        conversation_id=conversation_id,
    )


@app.get("/conversations", response_model=list[ConversationSummary])
async def list_conversations(user: CurrentUser = Depends(get_current_user)) -> list[ConversationSummary]:
    """List the caller's durable assistant conversations."""

    try:
        return [ConversationSummary(
            conversation_id=str(row["conversation_id"]),
            title=row["title"],
            created_at=str(row["created_at"]),
            updated_at=str(row["updated_at"]),
        ) for row in repository.conversations(user.user_id)]
    except Exception as exc:
        logger.exception("conversation_list_failed user_id=%s", user.user_id)
        raise HTTPException(status_code=503, detail="Conversation storage is unavailable") from exc


@app.get("/conversations/{conversation_id}/messages", response_model=list[ConversationMessage])
async def list_messages(conversation_id: str, user: CurrentUser = Depends(get_current_user)) -> list[ConversationMessage]:
    """Read a conversation only for its authenticated owner."""

    try:
        return [ConversationMessage(role=row["role"], content=row["content"], created_at=str(row["created_at"]))
                for row in repository.messages(conversation_id, user.user_id)]
    except Exception as exc:
        logger.exception("message_list_failed user_id=%s conversation_id=%s", user.user_id, conversation_id)
        raise HTTPException(status_code=503, detail="Conversation storage is unavailable") from exc


@app.post("/workflow/run")
async def run_incident_workflow(incident_id: str = Query(..., min_length=1), user: CurrentUser = Depends(get_current_user)) -> dict:
    """Run the investigation-to-risk flow without committing any resources."""

    statuses = repository.incident_statuses()
    if statuses.get(incident_id, {}).get("status") == "RESOLVED":
        raise HTTPException(status_code=409, detail="Incident is resolved and cannot be run again")
    logger.info("workflow_started user_id=%s incident_id=%s", user.user_id, incident_id)
    run_id = None
    if repository.client is not None:
        try:
            run_id = repository.start_workflow_run("INCIDENT", incident_id, user.user_id)
        except Exception:
            logger.exception("workflow_trace_start_failed incident_id=%s", incident_id)
    try:
        result = await assistant_graph.ainvoke({"operation": "INCIDENT", "incident_id": incident_id, "user_role": user.role})
    except Exception as exc:
        if run_id:
            try:
                repository.finish_workflow_run(run_id, "FAILED", error_code=type(exc).__name__)
            except Exception:
                logger.exception("workflow_trace_failure_update_failed run_id=%s", run_id)
        logger.exception("workflow_failed run_id=%s incident_id=%s", run_id, incident_id)
        raise
    if run_id:
        trace_steps = [
            ("investigate", result.get("investigation", {})),
            ("impact", {"affected_orders": len(result.get("impact", {}).get("affected_orders", [])), "shortfall": result.get("impact", {}).get("shortfall", {})}),
            ("propose", {"plan_id": result.get("proposal", {}).get("plan_id"), "allocation_count": len(result.get("proposal", {}).get("allocations", [])), "candidate_cost_inr": result.get("proposal", {}).get("candidate_cost_inr", 0)}),
            ("validate_risk", {"status": result.get("validation", {}).get("status"), "risk": result.get("validation", {}).get("risk"), "error_count": len(result.get("validation", {}).get("errors", []))}),
        ]
        for step_name, summary in trace_steps:
            try:
                repository.append_workflow_trace(run_id, step_name, "COMPLETED", summary)
            except Exception:
                logger.exception("workflow_trace_event_failed run_id=%s step=%s", run_id, step_name)
    persistence = None
    if repository.client is not None and result.get("proposal"):
        # Every run receives fresh immutable versions. This prevents reruns or
        # multiple candidate plans from colliding on (incident_id, version).
        next_version = repository.next_plan_version(incident_id)
        candidate_plans = [result["proposal"], *result.get("alternatives", [])]
        for offset, plan in enumerate(candidate_plans):
            plan["version"] = next_version + offset
            plan["plan_id"] = f"PLAN-{incident_id}-V{plan['version']}"
        result["proposal"] = candidate_plans[0]
        result["alternatives"] = candidate_plans[1:]
        persistence = repository.persist_plan(
            incident_id=incident_id, event_id=incident_id,
            snapshot_date=settings.business_snapshot_date,
            plan=result["proposal"], validation=result.get("validation", {}), actor_id=user.user_id,
        )
        for alternative in result.get("alternatives", []):
            repository.persist_plan(
                incident_id=incident_id, event_id=incident_id,
                snapshot_date=settings.business_snapshot_date,
                plan=alternative, validation=result.get("validation", {}), actor_id=user.user_id,
            )
    if run_id:
        try:
            repository.finish_workflow_run(run_id, "COMPLETED", result.get("route", "UNKNOWN"))
        except Exception:
            logger.exception("workflow_trace_finish_failed run_id=%s", run_id)
    logger.info("workflow_completed user_id=%s incident_id=%s route=%s run_id=%s", user.user_id, incident_id, result.get("route", "UNKNOWN"), run_id)
    return {
        "incident_id": incident_id,
        "route": result.get("route", "UNKNOWN"),
        "investigation": result.get("investigation", {}),
        "impact": result.get("impact", {}),
        "proposal": result.get("proposal", {}),
        "alternatives": result.get("alternatives", []),
        "plan_recommendation": result.get("plan_recommendation", ""),
        "validation": result.get("validation", {}),
        "answer": result.get("answer", ""),
        "persistence": persistence,
        "run_id": run_id,
    }


@app.get("/incidents/{incident_id}/customers")
async def incident_customers(incident_id: str, limit: int = 10, offset: int = 0, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return paginated customers whose open orders use disrupted components."""

    del user
    from .impact import ImpactCalculator

    impact = ImpactCalculator(operations_repository).calculate(incident_id)
    order_ids = impact.affected_orders
    if not order_ids:
        return {"items": [], "total": 0, "limit": limit, "offset": offset}
    placeholders = ",".join("?" for _ in order_ids)
    customers = {row["customer_id"]: row for row in repository.select("customers")}
    rows = []
    for order in repository.select("sales_orders"):
        if order.get("order_id") in order_ids:
            customer = customers.get(order.get("customer_id"), {})
            rows.append({**customer, "affected_orders": 1, "earliest_due_date": order.get("due_date")})
    grouped = {}
    for row in rows:
        key = row.get("customer_id")
        if key not in grouped: grouped[key] = row
        else: grouped[key]["affected_orders"] += 1; grouped[key]["earliest_due_date"] = min(grouped[key]["earliest_due_date"], row["earliest_due_date"])
    rows = sorted(grouped.values(), key=lambda x: (x.get("priority", ""), x.get("customer_id", "")))
    return {"items": rows[offset : offset + min(limit, 50)], "total": len(rows), "limit": limit, "offset": offset}


@app.get("/admin/incidents")
async def admin_incidents(user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Return an admin-only portfolio of incidents and calculated impacts."""

    del user
    from .impact import ImpactCalculator

    incidents = repository.select("disruptions")
    statuses = repository.incident_statuses()
    calculator = ImpactCalculator(operations_repository)
    items = []
    for incident in incidents:
        incident_id = incident.get("event_id", "")
        impact = calculator.calculate(incident_id)
        shortfall = sum(max(int(value), 0) for value in impact.shortfall.values())
        items.append({
            "incident_id": incident_id,
            "title": incident.get("title", incident_id),
            "event_type": incident.get("event_type", "UNKNOWN"),
            "effective_from": incident.get("effective_from", ""),
            "affected_orders": len(impact.affected_orders),
            "shortfall_pieces": shortfall,
            "delivery_deadline": min(impact.production_deadlines.values()) if impact.production_deadlines else None,
            "risk": "HIGH" if shortfall else "LOW",
            "route": "HUMAN_REQUIRED" if shortfall else "AUTO_COMPLETE",
            "status": statuses.get(incident_id, {}).get("status", "OPEN"),
        })
    if not any(item["incident_id"] == "EVT002" for item in items):
        items.append({
            "incident_id": "EVT002", "title": "Routine delivery confirmation",
            "event_type": "DELIVERY_CHECK", "effective_from": settings.business_snapshot_date,
            "affected_orders": 0, "shortfall_pieces": 0,
            "delivery_deadline": None, "risk": "LOW", "route": "AUTO_COMPLETE",
            "status": statuses.get("EVT002", {}).get("status", "OPEN"),
        })
    return {"items": items, "total": len(items)}


@app.get("/admin/settings/authority")
async def get_authority_setting(user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Return the current approval authority to an administrator."""

    del user
    try:
        rows = repository.select_where(
            "business_settings", "setting_key,numeric_value,updated_by,updated_at",
            {"setting_key": "extra_cost_authority_inr"}, 1,
        )
        if rows:
            row = rows[0]
            return {"extra_cost_authority_inr": float(row["numeric_value"]), "source": "supabase", **row}
        return {"extra_cost_authority_inr": settings.extra_cost_authority_inr, "source": "environment"}
    except Exception as exc:
        logger.exception("authority_setting_read_failed")
        raise HTTPException(status_code=503, detail="Authority setting is unavailable") from exc


@app.put("/admin/settings/authority")
async def update_authority_setting(request: AuthoritySettingsRequest, user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Update approval authority from the Admin screen and retain an audit row."""

    try:
        row = repository.update_approval_authority(request.extra_cost_authority_inr, user.user_id)
        logger.info("authority_setting_updated actor_id=%s value=%s", user.user_id, request.extra_cost_authority_inr)
        return {"extra_cost_authority_inr": float(row.get("numeric_value", request.extra_cost_authority_inr)), "source": "supabase", "updated_by": user.user_id}
    except Exception as exc:
        logger.exception("authority_setting_update_failed actor_id=%s", user.user_id)
        raise HTTPException(status_code=503, detail="Authority setting could not be updated") from exc


@app.post("/admin/incidents/{incident_id}/resolve")
async def resolve_admin_incident(incident_id: str, request: IncidentResolutionRequest, user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Resolve an incident from the admin screen and retain the source evidence."""

    if not any(row.get("event_id") == incident_id for row in repository.select("disruptions")):
        raise HTTPException(status_code=404, detail="Incident was not found")
    try:
        result = repository.resolve_incident(incident_id, user.user_id, settings.business_snapshot_date)
        logger.info("admin_incident_resolved actor_id=%s incident_id=%s note_length=%s", user.user_id, incident_id, len(request.note))
        return {"incident_id": incident_id, "status": "RESOLVED", "note": request.note, "record": result}
    except Exception as exc:
        logger.exception("admin_incident_resolve_failed actor_id=%s incident_id=%s", user.user_id, incident_id)
        raise HTTPException(status_code=503, detail="Incident status could not be saved. Apply the runtime migration first.") from exc


@app.post("/admin/incidents")
async def create_admin_incident(request: IncidentCreateRequest, user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Create a typed disruption event; only administrators may change this source table."""

    try:
        incident = request.model_dump(exclude_none=True)
        created = repository.create_disruption(incident)
        logger.info("admin_incident_created actor_id=%s event_id=%s", user.user_id, request.event_id)
        return {"item": created}
    except Exception as exc:
        logger.exception("admin_incident_create_failed actor_id=%s event_id=%s", user.user_id, request.event_id)
        raise HTTPException(status_code=400, detail="Incident could not be created. Check the ID and required fields.") from exc


@app.get("/incidents")
async def incidents_catalog(user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return selectable incident events for the authenticated Incident Room."""

    del user
    rows = repository.select("disruptions")
    items = [{
        "incident_id": row.get("event_id", ""),
        "title": row.get("title", row.get("event_id", "")),
        "event_type": row.get("event_type", "UNKNOWN"),
        "risk_hint": "HIGH",
    } for row in rows]
    if not any(item["incident_id"] == "EVT002" for item in items):
        items.append({"incident_id": "EVT002", "title": "Routine delivery confirmation", "event_type": "DELIVERY_CHECK", "risk_hint": "LOW"})
    return {"items": items, "total": len(items)}


@app.get("/admin/workflows/{run_id}/trace")
async def workflow_trace(run_id: str, user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Return a redacted workflow trace to an administrator."""

    del user
    try:
        return repository.workflow_trace(run_id)
    except Exception as exc:
        logger.exception("workflow_trace_read_failed run_id=%s", run_id)
        raise HTTPException(status_code=503, detail="Workflow trace is unavailable") from exc


@app.post("/plans/{plan_id}/approve")
async def approve_plan(plan_id: str, request: ApprovalRequest, user: CurrentUser = Depends(require_roles("APPROVER"))) -> dict:
    """Approve or reject a plan only through the server-side transaction boundary."""

    try:
        result = repository.approve_plan(plan_id, request.model_dump(), user.user_id)
        notification_count = 0
        notification_error = None
        if request.decision == "APPROVE":
            incident_id = repository.plan_incident(plan_id)
            message = f"SetuForge incident {incident_id or 'associated with plan ' + plan_id} was approved by an authorized approver."
            if incident_id:
                from .impact import ImpactCalculator
                impact = ImpactCalculator(operations_repository).calculate(incident_id)
                shortfall = sum(max(int(value), 0) for value in impact.shortfall.values())
                message += f" Impact summary: {len(impact.affected_orders)} affected order(s), {shortfall:,} piece supply shortfall. Review the approved plan for delivery and cost details."
            outbox = build_outbox_requests(
                plan_id, message,
                settings.allowed_notification_recipients,
            )
            try:
                notification_count = repository.enqueue_notifications([{
                    "plan_id": item.plan_id, "recipient": item.recipient, "message": item.message,
                    "idempotency_key": item.idempotency_key,
                } for item in outbox])
            except Exception as exc:  # approval remains durable; worker can be replayed later
                logger.exception("notification_outbox_failed plan_id=%s", plan_id)
                notification_error = "Notification outbox unavailable"
        result["notification_count"] = notification_count
        if notification_error:
            result["notification_error"] = notification_error
        return result
    except Exception as exc:
        logger.exception("plan_approval_failed plan_id=%s user_id=%s", plan_id, user.user_id)
        if "candidate exceeds approver extra-cost authority" in str(exc):
            raise HTTPException(status_code=409, detail="Plan cannot be approved because it exceeds the approver's extra-cost authority.") from exc
        if "failed validation rules" in str(exc):
            raise HTTPException(status_code=409, detail="Plan cannot be approved because validation failed. Review the rule violations and choose another plan.") from exc
        raise HTTPException(status_code=503, detail="Plan approval storage is unavailable") from exc


@app.post("/notifications/process")
async def process_notifications(user: CurrentUser = Depends(require_roles("ADMIN", "APPROVER"))) -> dict:
    """Send queued approved-plan notifications through the configured provider."""

    del user
    sender = TelegramNotificationSender(settings.telegram_bot_token, settings.telegram_chat_id) if settings.notification_provider.lower() == "telegram" else WebhookNotificationSender(settings.notification_webhook_url)
    try:
        return NotificationWorker(repository, sender).run_once()
    except Exception as exc:
        logger.exception("notification_worker_failed")
        raise HTTPException(status_code=503, detail="Notification worker could not process the outbox") from exc


frontend_dir = Path(__file__).resolve().parents[1] / "frontend"
app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

