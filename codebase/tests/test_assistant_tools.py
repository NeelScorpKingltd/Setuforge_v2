"""Tests for the O(1) Semantic Tool-Calling Assistant, RAG cleanup, and usage telemetry."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.assistant_tools import ASSISTANT_TOOL_SCHEMAS, AssistantToolExecutor
from setuforge_app.auth import CurrentUser, get_current_user
from setuforge_app.config import Settings
from setuforge_app.graph import build_workflow_graph
from setuforge_app.rag import document_chunks, local_search


class _FakeAssistantRepo:
    client = object()

    def __init__(self) -> None:
        self.tables = {
            "plants": [
                {"plant_id": "PL01", "name": "Pune Assembly", "city": "Pune", "production_days": 3},
                {"plant_id": "PL02", "name": "Noida Assembly", "city": "Noida", "production_days": 3},
                {"plant_id": "PL03", "name": "Chennai Assembly", "city": "Chennai", "production_days": 4},
            ],
            "components": [
                {"component_id": "C01", "name": "Control MCU", "hs_code": "8542"},
                {"component_id": "C02", "name": "Power Management IC", "hs_code": "8542"},
                {"component_id": "C03", "name": "Resistor Pack", "hs_code": "8504"},
            ],
            "customers": [
                {"customer_id": "CU1", "name": "Bharat Motors", "priority": "CRITICAL", "region": "West"},
                {"customer_id": "CU2", "name": "Deccan Grid", "priority": "NORMAL", "region": "South"},
            ],
            "products": [{"product_id": "P1", "contribution_margin_rate": 0.25}],
            "bom": [
                {"product_id": "P1", "component_id": "C01", "pieces_per_product": 2},
                {"product_id": "P1", "component_id": "C02", "pieces_per_product": 1},
            ],
            "sales_orders": [
                {"order_id": "O1", "customer_id": "CU1", "plant_id": "PL01", "due_date": "2026-11-23", "status": "OPEN"},
                {"order_id": "O2", "customer_id": "CU2", "plant_id": "PL02", "due_date": "2026-11-25", "status": "OPEN"},
            ],
            "sales_order_lines": [
                {"order_id": "O1", "product_id": "P1", "quantity": 1000, "unit_revenue_inr": 5000.0},
                {"order_id": "O2", "product_id": "P1", "quantity": 500, "unit_revenue_inr": 5000.0},
            ],
            "suppliers": [
                {"supplier_id": "S01", "name": "EastBridge Components", "country_code": "CN", "on_time_rate": 0.94, "quality_pass_rate": 0.96, "active": 1},
            ],
            "supplier_offers": [
                {"offer_id": "OF001", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "mode": "REGULAR", "currency": "INR", "price_per_quote_unit": 500.0, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 30.0, "offer_cap_pieces": 10000, "import_date": "2026-11-17", "expected_arrival_date": "2026-11-18"},
                {"offer_id": "OF002", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "mode": "EXPEDITE", "currency": "INR", "price_per_quote_unit": 500.0, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 100.0, "offer_cap_pieces": 1000, "import_date": "2026-11-11", "expected_arrival_date": "2026-11-12"},
            ],
            "supplier_capacity": [{"supplier_id": "S01", "spare_pieces": 20000}],
            "qualifications": [{"supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "status": "APPROVED"}],
            "fx_rates": [{"from_currency": "INR", "to_currency": "INR", "rate": 1.0}],
            "disruptions": [{"event_id": "EVT001", "title": "20% CN HS 8542 tariff", "policy_id": "POL-NEW", "effective_from": "2026-11-15"}],
            "tariff_policies": [{"policy_id": "POL-NEW", "hs_code": "8542", "origin_country": "CN", "rate": 0.2, "effective_from": "2026-11-15", "effective_until": ""}],
        }

    def select(self, table: str, columns: str = "*"):
        return self.tables.get(table, [])

    def incident_statuses(self):
        return {"EVT001": {"status": "PLAN_APPROVED"}}


def _make_executor() -> AssistantToolExecutor:
    repo = _FakeAssistantRepo()
    settings = Settings(_env_file=None, openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    return AssistantToolExecutor(repository=repo, operations_repository=object(), settings=settings)  # type: ignore[arg-type]


def test_tool_schemas_are_compact_and_read_only():
    assert len(ASSISTANT_TOOL_SCHEMAS) == 8
    names = {t["function"]["name"] for t in ASSISTANT_TOOL_SCHEMAS}
    assert "get_open_orders" in names
    assert "get_supplier_offers" in names
    assert "search_documents" in names


def test_bidirectional_entity_resolution_and_deduplicated_revenue():
    """PL01 <-> Pune and C01 <-> Control MCU resolve accurately without BOM fan-out."""

    ex = _make_executor()
    matched = ex.extract_matched_entities("What is happening at Pune plant for C01?")
    assert any(m.startswith("PL01 = Pune Assembly") for m in matched)
    assert any(m.startswith("C01 = Control MCU") for m in matched)
    assert not any(m.startswith(("PL02", "C03")) for m in matched)

    results, evidence = ex.execute_calls([
        {"name": "get_open_orders", "arguments": {"plant": "Pune", "component": "Control MCU"}},
    ])
    data = results[0]["data"]
    assert data["total_matching_orders"] == 1
    assert data["deduplicated_revenue_inr"] == 5000000.0
    row = data["orders"][0]
    assert row["order_id"] == "O1"
    assert row["plant_id"] == "PL01"
    assert "Pune Assembly" in row["plant_name"]
    assert row["required_pieces_filtered_components"] == 2000
    assert evidence[0]["id"] == "sql-open-orders"


def test_supplier_offers_tool_applies_import_date_tariff_gating():
    """OF002 (Nov 11) must be 0% tariff (₹600); OF001 (Nov 17) must be 20% (₹630)."""

    ex = _make_executor()
    results, _ = ex.execute_calls([
        {"name": "get_supplier_offers", "arguments": {"component": "C01", "incident_id": "EVT001"}},
    ])
    offers = {o["offer_id"]: o for o in results[0]["data"]["offers"]}
    assert offers["OF002"]["applied_tariff_pct"] == 0.0
    assert offers["OF002"]["landed_cost_inr_per_piece"] == 600.0
    assert offers["OF001"]["applied_tariff_pct"] == 20.0
    assert offers["OF001"]["landed_cost_inr_per_piece"] == 630.0


def test_rag_skips_readme_and_filters_stop_words(tmp_path: Path):
    (tmp_path / "README.md").write_text("tariff rules readme noise", encoding="utf-8")
    (tmp_path / "policy.txt").write_text("HS 8542 tariff effective November 15.", encoding="utf-8")
    chunks = document_chunks(str(tmp_path))
    assert all(c["metadata"]["source_id"].lower() != "readme.md" for c in chunks)
    results = local_search(chunks, "What is the tariff?", top_k=3)
    assert results
    assert results[0]["score"] == 1.0


def test_question_graph_runs_semantic_tools_and_merges_usage(monkeypatch):
    """QUESTION path executes LLM-planned tools and merges planner + synthesizer usage."""

    from setuforge_app import graph as graph_mod

    fake_repo = _FakeAssistantRepo()
    monkeypatch.setattr(graph_mod, "SupabaseRepository", lambda _s: fake_repo)
    monkeypatch.setattr(graph_mod, "SupabaseOperationsRepository", lambda _r: object())

    async def _fake_plan(self, system_prompt, user_prompt, tools, history=None):
        assert "PL01 = Pune Assembly" in user_prompt
        return (
            [{"name": "get_open_orders", "arguments": {"plant": "PL01", "component": "C01"}}],
            {"input_tokens": 120, "output_tokens": 25, "latency_ms": 110, "estimated_cost_inr": 0.003},
        )

    async def _fake_complete(self, system_prompt, user_prompt, history=None):
        assert "Pune Assembly" in user_prompt
        assert history == [{"role": "user", "content": "Prior question"}]
        return (
            "Order O1 at PL01 (Pune Assembly) depends on C01 (2,000 pcs).",
            {"input_tokens": 200, "output_tokens": 20, "latency_ms": 190, "estimated_cost_inr": 0.004},
        )

    monkeypatch.setattr(graph_mod.OpenChatClient, "plan_tool_calls", _fake_plan)
    monkeypatch.setattr(graph_mod.OpenChatClient, "complete_with_usage", _fake_complete)

    settings = Settings(_env_file=None, openchat_api_key="test-key", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    result = asyncio.run(
        build_workflow_graph(settings).ainvoke({
            "operation": "QUESTION",
            "question": "Which orders at PL01 depend on C01?",
            "history": [{"role": "user", "content": "Prior question"}],
        })
    )
    assert result["route"] == "AUTO_COMPLETE"
    assert "PL01 (Pune Assembly)" in result["answer"]
    assert result["usage"]["input_tokens"] == 320
    assert result["usage"]["output_tokens"] == 45
    assert result["usage"]["latency_ms"] == 300


def test_assistant_query_passes_history_and_records_usage(monkeypatch):
    """POST /assistant/query forwards recent conversation turns and logs usage telemetry."""

    captured: dict = {}

    class _FakeRepo:
        def messages(self, cid, uid):
            return [
                {"role": "user", "content": "Which orders depend on C01?"},
                {"role": "assistant", "content": "Order O1 at PL01."},
            ]

        def add_message(self, *args, **kwargs):
            return {}

        def record_assistant_usage(self, **kwargs):
            captured["usage"] = kwargs

    class _FakeGraph:
        async def ainvoke(self, state):
            captured["history"] = state.get("history")
            return {
                "answer": "O1 is CRITICAL.",
                "evidence": [{"id": "sql-open-orders", "metadata": {"source_id": "sales_orders", "text": "1 order"}}],
                "usage": {"input_tokens": 150, "output_tokens": 15, "latency_ms": 210, "estimated_cost_inr": 0.002},
            }

    monkeypatch.setattr(api, "repository", _FakeRepo())
    monkeypatch.setattr(api, "assistant_graph", _FakeGraph())
    api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", email="v@ex.com", role="VIEWER")
    try:
        res = TestClient(api.app).post(
            "/assistant/query",
            json={"question": "Which of those are CRITICAL?", "conversation_id": "conv-1"},
        )
        assert res.status_code == 200
        assert res.json()["usage"]["input_tokens"] == 150
        assert len(captured["history"]) == 2
        assert captured["usage"]["input_tokens"] == 150
        assert captured["usage"]["output_tokens"] == 15
        assert captured["usage"]["latency_ms"] == 210
    finally:
        api.app.dependency_overrides.clear()


def test_conversation_messages_evidence_delete_and_chat_ui_wiring(monkeypatch):
    """Messages include stored evidence, DELETE is owner-scoped, and index.html uses the chat thread UI."""

    deleted_calls: list[tuple[str, str]] = []

    class _FakeConvRepo:
        def messages(self, cid, uid):
            return [
                {
                    "role": "assistant",
                    "content": "Order O1 at PL01.",
                    "created_at": "2026-12-25T17:00:00+00:00",
                    "evidence": [{"id": "sql-open-orders", "metadata": {"source_id": "sales_orders", "text": "1 order"}}],
                }
            ]

        def delete_conversation(self, cid, uid):
            deleted_calls.append((cid, uid))
            return cid == "conv-1" and uid == "u1"

    api.app.dependency_overrides.clear()
    client = TestClient(api.app)
    assert client.delete("/conversations/conv-1").status_code == 401

    monkeypatch.setattr(api, "repository", _FakeConvRepo())
    api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", email="v@ex.com", role="VIEWER")
    try:
        msgs = client.get("/conversations/conv-1/messages")
        assert msgs.status_code == 200
        assert msgs.json()[0]["evidence"][0]["id"] == "sql-open-orders"

        ok = client.delete("/conversations/conv-1")
        assert ok.status_code == 200
        assert ok.json()["deleted"] is True
        assert ("conv-1", "u1") in deleted_calls

        missing = client.delete("/conversations/other-conv")
        assert missing.status_code == 404
    finally:
        api.app.dependency_overrides.clear()

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    for token in (
        'id="chatThread"',
        'id="askBtn"',
        "renderMarkdown(",
        "deleteConversation(",
        "window.assistantBusy",
    ):
        assert token in html


def test_get_supplier_offers_picks_valid_approved_qualification():
    """An expired qualification row must not mask a valid APPROVED row for the same tuple."""

    executor = _make_executor()
    executor.repository.tables["qualifications"] = [
        {"supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "status": "EXPIRED", "valid_from": "2025-01-01", "valid_until": "2025-12-31"},
        {"supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "status": "APPROVED", "valid_from": "2026-01-01", "valid_until": "2026-12-31"},
    ]
    results, _ = executor.execute_calls([
        {"name": "get_supplier_offers", "arguments": {"supplier": "S01", "component": "C01"}},
    ])
    offers = results[0]["data"]["offers"]
    assert offers
    assert all(offer["qualification_status"] == "APPROVED" for offer in offers)
