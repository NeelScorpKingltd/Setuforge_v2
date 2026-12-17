"""FastAPI entry point for the SetuForge MVP."""

from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

from .config import Settings
from .auth import CurrentUser, get_current_user
from .graph import build_assistant_graph
from .models import AssistantRequest, AssistantResponse, ConversationMessage, ConversationSummary
from .repositories import SupabaseRepository


settings = Settings()
assistant_graph = build_assistant_graph(settings)
repository = SupabaseRepository(settings)
app = FastAPI(title="SetuForge Electronics", version="0.1.0")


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
        raise HTTPException(status_code=503, detail="Conversation storage is unavailable") from exc


@app.get("/conversations/{conversation_id}/messages", response_model=list[ConversationMessage])
async def list_messages(conversation_id: str, user: CurrentUser = Depends(get_current_user)) -> list[ConversationMessage]:
    """Read a conversation only for its authenticated owner."""

    try:
        return [ConversationMessage(role=row["role"], content=row["content"], created_at=str(row["created_at"]))
                for row in repository.messages(conversation_id, user.user_id)]
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Conversation storage is unavailable") from exc


@app.post("/workflow/run")
async def run_incident_workflow(incident_id: str = "EVT001", user: CurrentUser = Depends(get_current_user)) -> dict:
    """Run the investigation-to-risk flow without committing any resources."""

    result = await assistant_graph.ainvoke({"operation": "INCIDENT", "incident_id": incident_id, "user_role": user.role})
    return {
        "incident_id": incident_id,
        "route": result.get("route", "UNKNOWN"),
        "investigation": result.get("investigation", {}),
        "impact": result.get("impact", {}),
        "proposal": result.get("proposal", {}),
        "validation": result.get("validation", {}),
        "answer": result.get("answer", ""),
    }


frontend_dir = Path(__file__).resolve().parents[1] / "frontend"
app.mount("/", StaticFiles(directory=frontend_dir, html=True), name="frontend")

