"""FastAPI entry point for the SetuForge MVP."""

import logging
import time
import uuid
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .approvals import build_approval_queue
from .auth import CurrentUser, get_current_user, require_roles
from .config import Settings, env_file_signature
from .graph import build_assistant_graph
from .live_data import build_live_data_payload
from .logging_config import configure_logging
from .models import (
    AdminUserCreateRequest,
    AdminUserRoleUpdateRequest,
    ApprovalRequest,
    AssistantRequest,
    AssistantResponse,
    AuthoritySettingsRequest,
    ConversationMessage,
    ConversationSummary,
    FxRateUpsertRequest,
    IncidentCreateRequest,
    IncidentResolutionRequest,
    NotificationStatusUpdateRequest,
    PlanReplanRequest,
    PlanSubmitRequest,
)
from .notifications import (
    NotificationWorker,
    TelegramNotificationSender,
    WebhookNotificationSender,
    build_outbox_requests,
)
from .overview import build_overview_payload
from .repositories import SupabaseOperationsRepository, SupabaseRepository
from .rules import effective_tariff_rate, pre_disruption_baseline_cost, resolve_fx_rate

configure_logging()
logger = logging.getLogger(__name__)
settings = Settings()
_env_signature = env_file_signature()


def _refresh_llm_settings() -> None:
    """Reload LLM settings in-place when a .env file changes on disk."""

    global _env_signature
    current = env_file_signature()
    if current == _env_signature:
        return
    fresh = Settings()
    settings.openchat_api_base_url = fresh.openchat_api_base_url
    settings.openchat_api_key = fresh.openchat_api_key
    settings.openchat_model = fresh.openchat_model
    _env_signature = current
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
        with SupabaseOperationsRepository.request_cache():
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
async def health() -> dict[str, object]:
    """Return a lightweight readiness response without exposing secrets."""

    _refresh_llm_settings()
    llm_ready = bool(settings.openchat_api_key.strip())
    return {
        "status": "ok",
        "service": "setuforge",
        "supabase_configured": repository.client is not None,
        "llm_configured": llm_ready,
        "llm_model": settings.openchat_model if llm_ready else "",
    }


@app.get("/auth/config")
async def auth_config() -> dict[str, str]:
    """Return only browser-safe Supabase Auth configuration."""

    return {"supabase_url": settings.supabase_url, "supabase_key": settings.supabase_key}


@app.get("/auth/me")
async def auth_me(user: CurrentUser = Depends(get_current_user)) -> dict[str, str]:
    """Return the server-verified identity and role."""

    return {"user_id": user.user_id, "email": user.email, "role": user.role}


@app.get("/live-data")
async def live_data(user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return full, enriched read-only operational datasets for the Live Data Explorer."""

    del user
    try:
        return build_live_data_payload(repository, settings)
    except Exception as exc:
        logger.exception("live_data_load_failed")
        raise HTTPException(status_code=503, detail="Live operational data is unavailable") from exc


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
        overview: dict = {}
        try:
            overview = build_overview_payload(repository, settings)
        except Exception:
            logger.exception("dashboard_overview_failed")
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
            "overview": overview,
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

    _refresh_llm_settings()
    conversation_id = request.conversation_id
    history: list[dict[str, str]] = []
    try:
        if conversation_id is None:
            conversation = repository.create_conversation(user.user_id, request.question[:80])
            conversation_id = str(conversation["conversation_id"])
        else:
            try:
                prior = repository.messages(conversation_id, user.user_id)
                history = [
                    {"role": str(m.get("role") or ""), "content": str(m.get("content") or "")}
                    for m in prior[-6:]
                    if m.get("role") in {"user", "assistant"}
                ]
            except Exception:
                history = []
        repository.add_message(conversation_id, user.user_id, "user", request.question)
        result = await assistant_graph.ainvoke(
            {
                "operation": "QUESTION",
                "question": request.question,
                "user_role": user.role,
                "history": history,
            }
        )
        answer = result.get("answer", "No answer generated.")
        evidence = result.get("evidence", [])
        usage = result.get("usage") or {}
        repository.add_message(conversation_id, user.user_id, "assistant", answer, evidence)
        if hasattr(repository, "record_assistant_usage"):
            repository.record_assistant_usage(
                user_role=user.role,
                question=request.question,
                model_name=settings.openchat_model,
                input_tokens=int(usage.get("input_tokens") or 0),
                output_tokens=int(usage.get("output_tokens") or 0),
                latency_ms=int(usage.get("latency_ms") or 0),
                estimated_cost_inr=float(usage.get("estimated_cost_inr") or 0.0),
            )
    except Exception as exc:
        logger.exception("assistant_query_failed user_id=%s conversation_id=%s", user.user_id, conversation_id)
        raise HTTPException(status_code=503, detail="Conversation storage or assistant provider is unavailable") from exc
    return AssistantResponse(
        answer=answer,
        evidence=evidence,
        model_used=settings.openchat_model,
        conversation_id=conversation_id,
        usage=usage,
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
        return [
            ConversationMessage(
                role=row["role"],
                content=row["content"],
                created_at=str(row["created_at"]),
                evidence=row.get("evidence") or [],
            )
            for row in repository.messages(conversation_id, user.user_id)
        ]
    except Exception as exc:
        logger.exception("message_list_failed user_id=%s conversation_id=%s", user.user_id, conversation_id)
        raise HTTPException(status_code=503, detail="Conversation storage is unavailable") from exc


@app.delete("/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Delete an assistant conversation strictly for its authenticated owner."""

    try:
        deleted = repository.delete_conversation(conversation_id, user.user_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Conversation was not found.")
        return {"deleted": True, "conversation_id": conversation_id}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("conversation_delete_failed user_id=%s conversation_id=%s", user.user_id, conversation_id)
        raise HTTPException(status_code=503, detail="Conversation could not be deleted") from exc


def _build_network_context() -> dict[str, dict]:
    """Return compact human-readable lookup metadata for the SVG impact map."""

    context: dict[str, dict] = {"suppliers": {}, "components": {}, "plants": {}}
    try:
        reliability_rows: list[dict] = []
        try:
            reliability_rows = repository.select("v_supplier_historical_reliability")
        except Exception:
            reliability_rows = []
        rel_map = {row["supplier_id"]: row for row in reliability_rows}
        for row in repository.select("suppliers"):
            sid = row.get("supplier_id")
            if not sid:
                continue
            stated_otd = round(float(row.get("on_time_rate") or 0) * 100, 1)
            rel = rel_map.get(sid)
            hist_otd = round(float(rel["historical_otd_pct"]), 1) if rel and rel.get("historical_otd_pct") is not None else None
            context["suppliers"][sid] = {
                "name": row.get("name", sid),
                "country_code": row.get("country_code", ""),
                "stated_otd_pct": stated_otd,
                "historical_otd_pct": hist_otd,
                "reliability_warning": hist_otd is not None and (stated_otd - hist_otd) >= 15.0,
            }
        for row in repository.select("components"):
            cid = row.get("component_id")
            if cid:
                context["components"][cid] = {"name": row.get("name", cid), "hs_code": row.get("hs_code", "")}
        for row in repository.select("plants"):
            pid = row.get("plant_id")
            if pid:
                context["plants"][pid] = {
                    "name": row.get("name", pid),
                    "city": row.get("city", ""),
                    "production_days": int(row.get("production_days") or 0),
                }
    except Exception:
        logger.exception("network_context_build_failed")
    return context


def _current_authority_limit() -> float:
    """Return the active extra-cost approval authority with safe env fallback."""

    try:
        return float(repository.approval_authority(settings.extra_cost_authority_inr))
    except Exception:
        return float(settings.extra_cost_authority_inr)


def _incident_approved_plan_map() -> dict[str, str]:
    """Return ``{incident_id: plan_id}`` for incidents with an ``APPROVED`` plan."""

    try:
        rows = repository.select("plans")
    except Exception:
        return {}
    approved: dict[str, tuple[int, str]] = {}
    for row in rows:
        if str(row.get("status") or "").upper() != "APPROVED":
            continue
        iid = str(row.get("incident_id") or "")
        pid = str(row.get("plan_id") or "")
        ver = int(row.get("version") or 0)
        if iid and pid and (iid not in approved or ver >= approved[iid][0]):
            approved[iid] = (ver, pid)
    return {iid: pid for iid, (_ver, pid) in approved.items()}


def _enrich_saved_plans(incident_id: str, plans: list[dict]) -> list[dict]:
    """Attach offer delivery/tariff/cost fields and true baseline delta to saved plans."""

    if not plans:
        return plans
    try:
        offer_rows_raw = repository.select("supplier_offers")
        if not offer_rows_raw:
            return plans
        suppliers_map = {row["supplier_id"]: row for row in repository.select("suppliers")}
        components_map = {row["component_id"]: row for row in repository.select("components")}
        fx_rows = repository.select("fx_rates")
        tariffs = repository.select("tariff_policies")
        disruptions = {row.get("event_id"): row for row in repository.select("disruptions")}
        policy_id = disruptions.get(incident_id, {}).get("policy_id")
        offer_rows_with_fx = [
            {**row, "fx_rate": resolve_fx_rate(row.get("currency"), fx_rows, settings.business_snapshot_date)}
            for row in offer_rows_raw
        ]
        offers_map = {row["offer_id"]: row for row in offer_rows_with_fx}
    except Exception:
        return plans

    enriched_plans: list[dict] = []
    for plan in plans:
        allocs = plan.get("allocations") or []
        if not allocs:
            enriched_plans.append(plan)
            continue
        enriched_allocs: list[dict] = []
        recomputed_total = 0.0
        for alloc in allocs:
            offer = offers_map.get(alloc.get("offer_id"), {})
            if not offer:
                enriched_allocs.append(alloc)
                continue
            sid = alloc.get("supplier_id") or offer.get("supplier_id", "")
            cid = alloc.get("component_id") or offer.get("component_id", "")
            qty = int(alloc.get("quantity_pieces") or 0)
            raw_fx = offer.get("fx_rate")
            currency = str(offer.get("currency") or "INR").upper()
            fx = 1.0 if currency == "INR" else (float(raw_fx) if raw_fx is not None else None)
            origin = str(suppliers_map.get(sid, {}).get("country_code") or "")
            hs = str(components_map.get(cid, {}).get("hs_code") or "")
            policy = next(
                (
                    t
                    for t in tariffs
                    if (not policy_id or t.get("policy_id") == policy_id)
                    and float(t.get("rate") or 0) > 0
                    and t.get("origin_country") == origin
                    and t.get("hs_code") == hs
                ),
                None,
            )
            import_date = str(offer.get("import_date") or offer.get("expected_arrival_date") or "")[:10]
            applied_tariff = effective_tariff_rate(import_date, policy)
            if fx is None:
                enriched_allocs.append({
                    **alloc,
                    "plant_id": offer.get("plant_id", alloc.get("plant_id", "")),
                    "mode": offer.get("mode", alloc.get("mode", "REGULAR")),
                    "expected_arrival_date": str(offer.get("expected_arrival_date") or "")[:10],
                    "import_date": import_date,
                    "tariff_rate": applied_tariff,
                    "unit_cost_inr": None,
                    "estimated_cost_inr": None,
                    "fx_missing": True,
                })
                continue
            pieces = max(int(offer.get("pieces_per_quote_unit") or 1), 1)
            base = float(offer.get("price_per_quote_unit") or 0.0) / pieces * fx
            freight = float(offer.get("freight_per_piece_inr") or 0.0)
            unit_cost = base + freight + (base * applied_tariff)
            est_cost = unit_cost * qty
            recomputed_total += est_cost
            enriched_allocs.append({
                **alloc,
                "plant_id": offer.get("plant_id", alloc.get("plant_id", "")),
                "mode": offer.get("mode", alloc.get("mode", "REGULAR")),
                "expected_arrival_date": str(offer.get("expected_arrival_date") or "")[:10],
                "import_date": import_date,
                "tariff_rate": applied_tariff,
                "unit_cost_inr": round(unit_cost, 2),
                "estimated_cost_inr": round(est_cost, 2),
                "fx_missing": False,
            })
        baseline = pre_disruption_baseline_cost(enriched_allocs, offer_rows_with_fx)
        cost_delta = round(recomputed_total - baseline, 2) if recomputed_total > 0 else float(plan.get("extra_cost_inr") or 0)
        enriched_plans.append({
            **plan,
            "allocations": enriched_allocs,
            "candidate_cost_inr": round(recomputed_total, 2) if recomputed_total > 0 else float(plan.get("candidate_cost_inr") or 0),
            "pre_event_cost_inr": baseline,
            "cost_delta_inr": cost_delta,
            "extra_cost_inr": cost_delta,
        })
    return enriched_plans


@app.get("/incidents/{incident_id}/plans")
async def incident_plans(incident_id: str, user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return persisted draft/approved plans so approvers can review without re-running."""

    del user
    plans = _enrich_saved_plans(incident_id, repository.latest_incident_plans(incident_id))
    approved_plan = next((p for p in plans if str(p.get("status") or "").upper() == "APPROVED"), None)
    incident_status = "OPEN"
    try:
        statuses = repository.incident_statuses()
        raw_status = str(statuses.get(incident_id, {}).get("status") or "").upper()
        if raw_status:
            incident_status = raw_status
    except Exception:
        incident_status = "OPEN"
    if approved_plan and incident_status != "RESOLVED":
        incident_status = "PLAN_APPROVED"
    elif plans and incident_status == "OPEN":
        incident_status = "PENDING_APPROVAL" if any(str(p.get("status") or "").upper() == "PENDING_APPROVAL" for p in plans) else "INVESTIGATED"

    impact_payload: dict = {}
    try:
        from .impact import ImpactCalculator
        impact_payload = ImpactCalculator(operations_repository).calculate(incident_id).model_dump()
    except Exception:
        impact_payload = {}

    notif_summary = {"pending": 0, "sent": 0, "failed": 0}
    try:
        plan_ids = [p["plan_id"] for p in plans if p.get("plan_id")]
        notif_summary = repository.incident_notification_summary(plan_ids)
    except Exception:
        notif_summary = {"pending": 0, "sent": 0, "failed": 0}

    return {
        "incident_id": incident_id,
        "incident_status": incident_status,
        "approved_plan": approved_plan,
        "impact": impact_payload,
        "notification_summary": notif_summary,
        "items": plans,
        "total": len(plans),
        "network_context": _build_network_context(),
        "authority_limit_inr": _current_authority_limit(),
    }


@app.post("/workflow/run")
async def run_incident_workflow(incident_id: str = Query(..., min_length=1), user: CurrentUser = Depends(require_roles("ANALYST", "APPROVER"))) -> dict:
    """Run the investigation-to-risk flow without committing any resources."""

    _refresh_llm_settings()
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
                plan=alternative,
                validation=alternative.get("validation") or result.get("validation", {}),
                actor_id=user.user_id,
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
        "usage": result.get("usage", {}),
        "network_context": _build_network_context(),
        "authority_limit_inr": _current_authority_limit(),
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


@app.get("/admin/fx-rates")
async def list_admin_fx_rates(user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """List stored FX exchange rates to INR for administrator review."""

    del user
    try:
        rows = repository.select("fx_rates")
        rows.sort(key=lambda r: (str(r.get("valid_on") or ""), str(r.get("from_currency") or "")), reverse=True)
        return {"items": rows, "snapshot_date": settings.business_snapshot_date}
    except Exception as exc:
        logger.exception("admin_fx_rates_read_failed")
        raise HTTPException(status_code=503, detail="FX rates are unavailable") from exc


@app.post("/admin/fx-rates")
async def upsert_admin_fx_rate(request: FxRateUpsertRequest, user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Add or update an authorized FX rate to INR for a business date."""

    curr = request.from_currency.strip().upper()
    if curr == "INR":
        raise HTTPException(status_code=400, detail="INR to INR rate is fixed at 1.0")
    valid_date = (request.valid_on or settings.business_snapshot_date)[:10]
    try:
        row = repository.upsert_fx_rate(curr, request.rate, valid_date, request.source_doc_id)
        logger.info("fx_rate_upserted actor_id=%s currency=%s rate=%s valid_on=%s", user.user_id, curr, request.rate, valid_date)
        return {"item": row}
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("admin_fx_rate_upsert_failed actor_id=%s currency=%s", user.user_id, curr)
        raise HTTPException(status_code=503, detail="FX rate could not be saved") from exc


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


@app.get("/admin/users")
async def list_admin_users(user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Return workspace users and their server-verified roles to an administrator."""

    del user
    try:
        users = repository.list_auth_users()
        return {"items": users, "total": len(users)}
    except Exception as exc:
        logger.exception("admin_users_list_failed")
        raise HTTPException(status_code=503, detail="User directory is unavailable. Ensure SUPABASE_SERVICE_ROLE_KEY is configured.") from exc


@app.post("/admin/users")
async def create_admin_user(request: AdminUserCreateRequest, user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Provision a new Supabase Auth user with an admin-assigned application role."""

    try:
        created = repository.create_auth_user(
            request.email, request.password, request.role, request.email_confirm
        )
        logger.info(
            "admin_user_created actor_id=%s target_user_id=%s role=%s",
            user.user_id, created["user_id"], created["role"],
        )
        return {"item": created}
    except RuntimeError as exc:
        logger.exception("admin_user_create_unconfigured actor_id=%s", user.user_id)
        raise HTTPException(status_code=503, detail="User provisioning requires SUPABASE_SERVICE_ROLE_KEY on the server.") from exc
    except Exception as exc:
        logger.exception("admin_user_create_failed actor_id=%s role=%s", user.user_id, request.role)
        detail = str(exc).lower()
        if any(token in detail for token in ("already", "registered", "exists")):
            raise HTTPException(status_code=409, detail="A user with that email already exists.") from exc
        raise HTTPException(status_code=400, detail="User could not be created. Check the email and password.") from exc


@app.put("/admin/users/{user_id}/role")
async def update_admin_user_role(user_id: str, request: AdminUserRoleUpdateRequest, user: CurrentUser = Depends(require_roles("ADMIN"))) -> dict:
    """Update an existing user's server-side application role."""

    if user_id == user.user_id and request.role != "ADMIN":
        raise HTTPException(status_code=400, detail="Administrators cannot remove their own ADMIN role")
    try:
        updated = repository.update_auth_user_role(user_id, request.role)
        logger.info(
            "admin_user_role_updated actor_id=%s target_user_id=%s role=%s",
            user.user_id, user_id, updated["role"],
        )
        return {"item": updated}
    except RuntimeError as exc:
        logger.exception("admin_user_role_update_unconfigured actor_id=%s target_user_id=%s", user.user_id, user_id)
        raise HTTPException(status_code=503, detail="Role management requires SUPABASE_SERVICE_ROLE_KEY on the server.") from exc
    except Exception as exc:
        logger.exception("admin_user_role_update_failed actor_id=%s target_user_id=%s", user.user_id, user_id)
        if "not found" in str(exc).lower():
            raise HTTPException(status_code=404, detail="User was not found.") from exc
        raise HTTPException(status_code=400, detail="User role could not be updated.") from exc


@app.get("/incidents")
async def incidents_catalog(user: CurrentUser = Depends(get_current_user)) -> dict:
    """Return selectable incident events for the authenticated Incident Room."""

    del user
    rows = repository.select("disruptions")
    try:
        statuses = repository.incident_statuses()
    except Exception:
        statuses = {}
    approved_map = _incident_approved_plan_map()

    def _lifecycle_status(event_id: str) -> str:
        raw = str(statuses.get(event_id, {}).get("status") or "OPEN").upper()
        if raw != "RESOLVED" and event_id in approved_map:
            return "PLAN_APPROVED"
        return raw

    items = [{
        "incident_id": row.get("event_id", ""),
        "title": row.get("title", row.get("event_id", "")),
        "event_type": row.get("event_type", "UNKNOWN"),
        "risk_hint": "HIGH",
        "status": _lifecycle_status(row.get("event_id", "")),
        "approved_plan_id": approved_map.get(row.get("event_id", ""), ""),
    } for row in rows]
    if not any(item["incident_id"] == "EVT002" for item in items):
        items.append({
            "incident_id": "EVT002",
            "title": "Routine delivery confirmation",
            "event_type": "DELIVERY_CHECK",
            "risk_hint": "LOW",
            "status": _lifecycle_status("EVT002"),
            "approved_plan_id": approved_map.get("EVT002", ""),
        })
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


@app.get("/approvals/queue")
async def approvals_queue(user: CurrentUser = Depends(require_roles("APPROVER"))) -> dict:
    """Return cross-incident approval requests hydrated with live impact and guardrails."""

    del user
    try:
        payload = build_approval_queue(repository, operations_repository, settings)
        payload["network_context"] = _build_network_context()
        return payload
    except Exception as exc:
        logger.exception("approvals_queue_failed")
        raise HTTPException(status_code=503, detail="Approval queue is unavailable") from exc


@app.post("/plans/{plan_id}/submit")
async def submit_plan(plan_id: str, request: PlanSubmitRequest, user: CurrentUser = Depends(require_roles("ANALYST", "APPROVER"))) -> dict:
    """Promote one chosen draft/validated plan into the Approver's Pending queue."""

    try:
        updated = repository.submit_plan_for_approval(plan_id, user.user_id, user.email, request.note.strip())
        logger.info("plan_submitted_for_approval actor_id=%s plan_id=%s", user.user_id, plan_id)
        return {"item": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("plan_submit_failed plan_id=%s user_id=%s", plan_id, user.user_id)
        raise HTTPException(status_code=503, detail="Plan could not be submitted for approval") from exc


@app.post("/plans/{plan_id}/replan")
async def request_replan(plan_id: str, request: PlanReplanRequest, user: CurrentUser = Depends(require_roles("APPROVER"))) -> dict:
    """Send a submitted plan back for re-planning with approver feedback."""

    try:
        updated = repository.request_plan_replan(plan_id, user.user_id, request.note.strip())
        logger.info("plan_replan_requested actor_id=%s plan_id=%s", user.user_id, plan_id)
        return {"item": updated}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("plan_replan_failed plan_id=%s user_id=%s", plan_id, user.user_id)
        raise HTTPException(status_code=503, detail="Re-plan request could not be recorded") from exc


@app.post("/plans/{plan_id}/approve")
async def approve_plan(plan_id: str, request: ApprovalRequest, user: CurrentUser = Depends(require_roles("APPROVER"))) -> dict:
    """Approve or reject a plan only through the server-side transaction boundary."""

    try:
        effective_note = request.note.strip()
        if request.override_authority:
            if request.decision != "APPROVE":
                raise HTTPException(status_code=400, detail="Authority override only applies to APPROVE decisions.")
            if user.role != "ADMIN":
                raise HTTPException(
                    status_code=403,
                    detail="Only an Administrator may authorize an executive over-authority override.",
                )
            if len(effective_note) < 10:
                raise HTTPException(
                    status_code=400,
                    detail="Executive authority override requires a justification note (min 10 characters).",
                )
            effective_note = f"[EXECUTIVE AUTHORITY OVERRIDE] {effective_note}"
        result = repository.approve_plan(plan_id, request.model_dump(), user.user_id)
        if effective_note:
            try:
                repository.record_plan_decision_note(plan_id, effective_note)
            except Exception:
                logger.exception("plan_decision_note_failed plan_id=%s", plan_id)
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
            except Exception:  # approval remains durable; worker can be replayed later
                logger.exception("notification_outbox_failed plan_id=%s", plan_id)
                notification_error = "Notification outbox unavailable"
        result["notification_count"] = notification_count
        if notification_error:
            result["notification_error"] = notification_error
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("plan_approval_failed plan_id=%s user_id=%s", plan_id, user.user_id)
        msg = str(exc)
        if "incident already has an approved recovery plan" in msg:
            raise HTTPException(status_code=409, detail="This incident already has an approved recovery plan.") from exc
        if "candidate exceeds approver extra-cost authority" in msg:
            raise HTTPException(status_code=409, detail="Plan cannot be approved because it exceeds the approver's extra-cost authority.") from exc
        if "failed validation rules" in msg:
            raise HTTPException(status_code=409, detail="Plan cannot be approved because validation failed. Review the rule violations and choose another plan.") from exc
        if "stale or already committed plan version" in msg:
            raise HTTPException(status_code=409, detail="This plan version is stale or already committed. Refresh and try again.") from exc
        if "supplier capacity evidence is stale" in msg:
            raise HTTPException(status_code=409, detail="Supplier capacity evidence is stale (>7 days) and requires reconfirmation before approval.") from exc
        if "usable inventory changed since plan creation" in msg:
            raise HTTPException(status_code=409, detail="Usable inventory changed since this plan was created. Re-run the investigation to replan.") from exc
        if "current supplier capacity is insufficient" in msg:
            raise HTTPException(status_code=409, detail="Current supplier capacity is insufficient to commit this plan.") from exc
        if "plan facts changed or qualification is no longer valid" in msg:
            raise HTTPException(status_code=409, detail="Offer terms, MOQ/order multiples, or supplier qualification changed since this plan was created.") from exc
        raise HTTPException(status_code=503, detail="Plan approval storage is unavailable") from exc


@app.post("/notifications/process")
async def process_notifications(user: CurrentUser = Depends(require_roles("ADMIN", "APPROVER"))) -> dict:
    """Send queued approved-plan notifications through the configured provider."""

    del user
    sender = (
        TelegramNotificationSender(settings.telegram_bot_token, settings.telegram_chat_id)
        if settings.notification_provider.lower() == "telegram"
        else WebhookNotificationSender(settings.notification_webhook_url, settings.notification_webhook_secret)
    )
    try:
        return NotificationWorker(repository, sender, max_attempts=settings.max_notification_attempts).run_once()
    except Exception as exc:
        logger.exception("notification_worker_failed")
        raise HTTPException(status_code=503, detail="Notification worker could not process the outbox") from exc


@app.post("/notifications/{notification_id}/status")
async def update_notification_status(
    notification_id: int,
    request: NotificationStatusUpdateRequest,
    user: CurrentUser = Depends(require_roles("ADMIN", "APPROVER")),
) -> dict:
    """Record delivery or recipient acknowledgement distinct from provider acceptance."""

    try:
        if request.status == "DELIVERED":
            repository.mark_notification_delivered(notification_id)
        else:
            repository.mark_notification_acknowledged(notification_id)
        logger.info("notification_status_updated actor_id=%s notification_id=%s status=%s", user.user_id, notification_id, request.status)
        return {"notification_id": notification_id, "status": request.status}
    except Exception as exc:
        logger.exception("notification_status_update_failed notification_id=%s", notification_id)
        raise HTTPException(status_code=503, detail="Notification status could not be updated") from exc


frontend_dir = Path(__file__).resolve().parents[1] / "frontend"
app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

