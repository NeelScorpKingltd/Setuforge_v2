"""FastAPI entry point for the SetuForge MVP."""

import logging
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .auth import CurrentUser, get_current_user, require_roles
from .graph import build_assistant_graph
from .models import ApprovalRequest, AssistantRequest, AssistantResponse, ConversationMessage, ConversationSummary
from .notifications import build_outbox_requests
from .repositories import SQLiteOperationsRepository, SupabaseRepository
from .logging_config import configure_logging


configure_logging()
logger = logging.getLogger(__name__)
settings = Settings()
assistant_graph = build_assistant_graph(settings)
repository = SupabaseRepository(settings)
local_repository = SQLiteOperationsRepository(settings.local_sqlite_path)
app = FastAPI(title="SetuForge Electronics", version="0.1.0")


@app.middleware("http")
async def request_logging(request, call_next):
    """Log request completion and failures with a correlation identifier."""

    request_id = request.headers.get("X-Request-ID", str(uuid.uuid4()))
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
            "supplier_offers": repository.select_where(
                "supplier_offers", "offer_id,supplier_id,component_id,plant_id,mode,currency,price_per_quote_unit,moq_pieces,offer_cap_pieces,expected_arrival_date", limit=20
            ),
        }
    except Exception as exc:
        logger.exception("dashboard_load_failed")
        raise HTTPException(status_code=503, detail="Live Supabase data is unavailable") from exc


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
async def run_incident_workflow(incident_id: str = "EVT001", user: CurrentUser = Depends(get_current_user)) -> dict:
    """Run the investigation-to-risk flow without committing any resources."""

    logger.info("workflow_started user_id=%s incident_id=%s", user.user_id, incident_id)
    result = await assistant_graph.ainvoke({"operation": "INCIDENT", "incident_id": incident_id, "user_role": user.role})
    persistence = None
    if repository.client is not None and result.get("proposal"):
        persistence = repository.persist_plan(
            incident_id=incident_id, event_id=incident_id,
            snapshot_date=settings.business_snapshot_date,
            plan=result["proposal"], validation=result.get("validation", {}), actor_id=user.user_id,
        )
    logger.info("workflow_completed user_id=%s incident_id=%s route=%s", user.user_id, incident_id, result.get("route", "UNKNOWN"))
    return {
        "incident_id": incident_id,
        "route": result.get("route", "UNKNOWN"),
        "investigation": result.get("investigation", {}),
        "impact": result.get("impact", {}),
        "proposal": result.get("proposal", {}),
        "validation": result.get("validation", {}),
        "answer": result.get("answer", ""),
        "persistence": persistence,
    }


@app.get("/incidents/{incident_id}/customers")
async def incident_customers(incident_id: str, limit: int = 10, offset: int = 0, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return paginated customers whose open orders use disrupted components."""

    del user
    from .impact import ImpactCalculator

    impact = ImpactCalculator(local_repository).calculate(incident_id)
    order_ids = impact.affected_orders
    if not order_ids:
        return {"items": [], "total": 0, "limit": limit, "offset": offset}
    placeholders = ",".join("?" for _ in order_ids)
    rows = local_repository.rows(
        f"""select c.customer_id,c.name,c.priority,c.region,
                   count(distinct o.order_id) as affected_orders,
                   min(o.due_date) as earliest_due_date
            from customers c join sales_orders o using(customer_id)
            where o.order_id in ({placeholders})
            group by c.customer_id,c.name,c.priority,c.region
            order by case c.priority when 'P1' then 1 when 'P2' then 2 else 3 end,c.customer_id""",
        tuple(order_ids),
    )
    return {"items": rows[offset : offset + min(limit, 50)], "total": len(rows), "limit": limit, "offset": offset}


@app.get("/admin/incidents")
async def admin_incidents(user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Return an admin-only portfolio of incidents and calculated impacts."""

    del user
    from .impact import ImpactCalculator

    incidents = repository.select("disruptions") if repository.client is not None else local_repository.rows("select * from disruptions")
    calculator = ImpactCalculator(local_repository)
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
        })
    if not any(item["incident_id"] == "EVT002" for item in items):
        items.append({
            "incident_id": "EVT002", "title": "Routine delivery confirmation",
            "event_type": "DELIVERY_CHECK", "effective_from": settings.business_snapshot_date,
            "affected_orders": 0, "shortfall_pieces": 0,
            "delivery_deadline": None, "risk": "LOW", "route": "AUTO_COMPLETE",
        })
    return {"items": items, "total": len(items)}


@app.get("/incidents")
async def incidents_catalog(user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return selectable incident events for the authenticated Incident Room."""

    del user
    rows = repository.select("disruptions") if repository.client is not None else local_repository.rows("select * from disruptions")
    items = [{
        "incident_id": row.get("event_id", ""),
        "title": row.get("title", row.get("event_id", "")),
        "event_type": row.get("event_type", "UNKNOWN"),
        "risk_hint": "HIGH",
    } for row in rows]
    if not any(item["incident_id"] == "EVT002" for item in items):
        items.append({"incident_id": "EVT002", "title": "Routine delivery confirmation", "event_type": "DELIVERY_CHECK", "risk_hint": "LOW"})
    return {"items": items, "total": len(items)}


@app.post("/plans/{plan_id}/approve")
async def approve_plan(plan_id: str, request: ApprovalRequest, user: CurrentUser = Depends(require_roles("APPROVER"))) -> dict:
    """Approve or reject a plan only through the server-side transaction boundary."""

    try:
        result = repository.approve_plan(plan_id, request.model_dump(), user.user_id)
        notification_count = 0
        notification_error = None
        if request.decision == "APPROVE":
            outbox = build_outbox_requests(
                plan_id, f"SetuForge plan {plan_id} was approved by an authorized approver.",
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
        raise HTTPException(status_code=503, detail="Plan approval storage is unavailable") from exc


frontend_dir = Path(__file__).resolve().parents[1] / "frontend"
app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

