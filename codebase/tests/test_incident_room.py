"""Tests for Incident Room workspace, saved-plan handoff, and 4-stage SVG flow map."""

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import CurrentUser, get_current_user
from setuforge_app.config import Settings
from setuforge_app.graph import build_workflow_graph


def test_get_incident_plans_requires_auth_and_returns_context(monkeypatch):
    """GET /incidents/{id}/plans requires auth and returns saved plans + network_context."""

    api.app.dependency_overrides.clear()
    client = TestClient(api.app)
    assert client.get("/incidents/EVT001/plans").status_code == 401

    class _FakeRepo:
        def latest_incident_plans(self, incident_id: str, limit: int = 8):
            return [
                {
                    "plan_id": "PLAN-EVT001-V12",
                    "incident_id": incident_id,
                    "version": 12,
                    "status": "VALIDATED",
                    "candidate_cost_inr": 150000.0,
                    "extra_cost_inr": 50000.0,
                    "created_by": "analyst-1",
                    "created_at": "2026-12-25T10:00:00+00:00",
                    "allocations": [
                        {"offer_id": "OF1", "supplier_id": "S01", "component_id": "C01", "quantity_pieces": 100}
                    ],
                    "validation": {"status": "VALID", "errors": [], "warnings": []},
                }
            ]

        def select(self, table: str, columns: str = "*"):
            if table == "suppliers":
                return [{"supplier_id": "S01", "name": "EastBridge", "country_code": "CN", "on_time_rate": 0.94}]
            if table == "components":
                return [{"component_id": "C01", "name": "Control MCU", "hs_code": "8542"}]
            if table == "plants":
                return [{"plant_id": "PL01", "name": "Pune Assembly", "city": "Pune", "production_days": 3}]
            if table == "v_supplier_historical_reliability":
                return [{"supplier_id": "S01", "historical_otd_pct": 75.8}]
            return []

        def approval_authority(self, fallback: float) -> float:
            return 600000.0

    monkeypatch.setattr(api, "repository", _FakeRepo())
    monkeypatch.setattr(api, "operations_repository", type("_NoOps", (), {"affected_components": lambda self, _e: []})())
    try:
        for role in ("APPROVER", "ANALYST", "VIEWER"):
            api.app.dependency_overrides[get_current_user] = lambda r=role: CurrentUser(
                user_id=f"u-{r}", email=f"{r.lower()}@example.com", role=r
            )
            response = client.get("/incidents/EVT001/plans")
            assert response.status_code == 200
            body = response.json()
            assert body["incident_id"] == "EVT001"
            assert body["total"] == 1
            assert body["items"][0]["plan_id"] == "PLAN-EVT001-V12"
            assert body["network_context"]["suppliers"]["S01"]["name"] == "EastBridge"
            assert body["network_context"]["suppliers"]["S01"]["reliability_warning"] is True
            assert body["network_context"]["components"]["C01"]["name"] == "Control MCU"
            assert body["network_context"]["plants"]["PL01"]["city"] == "Pune"
            assert body["authority_limit_inr"] == 600000.0
    finally:
        api.app.dependency_overrides.clear()


def test_enrich_plan_attaches_tariff_and_mode_metadata(monkeypatch):
    """Workflow enrichment must attach mode, import_date, and tariff_rate per allocation."""

    from setuforge_app import graph as graph_mod

    class _FakeRepo:
        client = object()

        def select(self, table: str, columns: str = "*"):
            return [{"event_id": "EVT001", "title": "Tariff shock"}] if table == "disruptions" else []

        def approval_authority(self, fallback: float) -> float:
            return fallback

    class _FakeOpsRepo:
        def __init__(self, repo) -> None:
            self.repo = repo

        def affected_components(self, event_id: str) -> list[str]:
            return ["C01"]

        def open_order_requirements(self, component_ids: list[str]) -> list[dict]:
            return [
                {
                    "order_id": "O1",
                    "customer_id": "CU1",
                    "customer_priority": "CRITICAL",
                    "plant_id": "PL01",
                    "component_id": "C01",
                    "required_pieces": 100,
                    "due_date": "2026-11-23",
                    "production_days": 3,
                    "status": "OPEN",
                }
            ]

        def inventory(self, component_ids: list[str]) -> list[dict]:
            return []

        def confirmed_inbound(self, component_ids: list[str]) -> list[dict]:
            return []

        def candidate_offers(self, event_id: str, component_ids: list[str]) -> list[dict]:
            return [
                {
                    "offer_id": "OF1",
                    "supplier_id": "S01",
                    "component_id": "C01",
                    "plant_id": "PL01",
                    "mode": "EXPEDITE",
                    "price_per_quote_unit": 100.0,
                    "pieces_per_quote_unit": 1,
                    "freight_per_piece_inr": 5.0,
                    "currency": "INR",
                    "moq_pieces": 10,
                    "order_multiple_pieces": 10,
                    "offer_cap_pieces": 500,
                    "supplier_capacity_pieces": 500,
                    "supplier_active": 1,
                    "qualification_valid": 1,
                    "expected_arrival_date": "2026-11-12",
                    "import_date": "2026-11-11",
                    "valid_until": "2026-11-30",
                    "tariff_rate": 0.2,
                    "fx_rate": 1.0,
                }
            ]

    monkeypatch.setattr(graph_mod, "SupabaseRepository", lambda _s: _FakeRepo())
    monkeypatch.setattr(graph_mod, "SupabaseOperationsRepository", _FakeOpsRepo)
    settings = Settings(_env_file=None, openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    result = asyncio.run(build_workflow_graph(settings).ainvoke({"operation": "INCIDENT", "incident_id": "EVT001"}))
    alloc = result["proposal"]["allocations"][0]
    assert alloc["mode"] == "EXPEDITE"
    assert alloc["import_date"] == "2026-11-11"
    assert alloc["tariff_rate"] == 0.2


def test_frontend_incident_room_cleanup_and_svg_flow_map():
    """Incident Room must remove compactWorkflow/duplicate runIncident and include SVG flow map."""

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "compactWorkflow" not in html
    assert html.count("async function runIncident(") == 1
    for token in (
        'id="stageInvestigate"',
        "selectIncidentTab(",
        "loadSavedIncidentPlans(",
        "renderImpactFlowMap(",
        'id="flowSvg"',
        'id="committedPlanBanner"',
        'id="runIncidentBtn"',
        "PLAN_APPROVED",
        "APPROVED · COMMITTED",
    ):
        assert token in html


def test_incident_lifecycle_catalog_plans_and_double_approval_guard(monkeypatch):
    """GET /incidents, GET /incidents/{id}/plans, and approve_plan enforce lifecycle states."""

    class _FakeLifecycleRepo:
        def select(self, table: str, columns: str = "*"):
            if table == "disruptions":
                return [{"event_id": "EVT001", "title": "20% CN tariff", "event_type": "TARIFF"}]
            if table == "plans":
                return [{"incident_id": "EVT001", "plan_id": "PLAN-EVT001-V22", "version": 22, "status": "APPROVED"}]
            return []

        def incident_statuses(self):
            return {"EVT001": {"status": "PLAN_APPROVED"}}

        def latest_incident_plans(self, incident_id: str, limit: int = 8):
            return [
                {
                    "plan_id": "PLAN-EVT001-V25",
                    "incident_id": incident_id,
                    "version": 25,
                    "status": "VALIDATED",
                    "candidate_cost_inr": 4373000.0,
                    "extra_cost_inr": 533000.0,
                    "allocations": [],
                    "validation": {"status": "VALID", "errors": [], "warnings": []},
                },
                {
                    "plan_id": "PLAN-EVT001-V22",
                    "incident_id": incident_id,
                    "version": 22,
                    "status": "APPROVED",
                    "candidate_cost_inr": 4373000.0,
                    "extra_cost_inr": 533000.0,
                    "allocations": [],
                    "validation": {"status": "VALID", "errors": [], "warnings": []},
                },
            ]

        def incident_notification_summary(self, plan_ids: list[str]):
            return {"pending": 1, "sent": 0, "failed": 0}

        def approval_authority(self, fallback: float) -> float:
            return 600000.0

        def approve_plan(self, plan_id: str, request: dict, actor_id: str):
            raise RuntimeError("incident already has an approved recovery plan")

    monkeypatch.setattr(api, "repository", _FakeLifecycleRepo())
    monkeypatch.setattr(api, "operations_repository", type("_NoOps", (), {"affected_components": lambda self, _e: []})())
    client = TestClient(api.app)
    try:
        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="u-app", email="approver@example.com", role="APPROVER"
        )
        cat = client.get("/incidents")
        assert cat.status_code == 200
        evt1 = next(i for i in cat.json()["items"] if i["incident_id"] == "EVT001")
        assert evt1["status"] == "PLAN_APPROVED"
        assert evt1["approved_plan_id"] == "PLAN-EVT001-V22"

        plans = client.get("/incidents/EVT001/plans")
        assert plans.status_code == 200
        body = plans.json()
        assert body["incident_status"] == "PLAN_APPROVED"
        assert body["approved_plan"]["plan_id"] == "PLAN-EVT001-V22"
        assert body["notification_summary"] == {"pending": 1, "sent": 0, "failed": 0}
        assert "impact" in body

        dup = client.post(
            "/plans/PLAN-EVT001-V25/approve",
            json={"plan_version": 25, "decision": "APPROVE", "idempotency_key": "dup-key-1"},
        )
        assert dup.status_code == 409
        assert "already has an approved" in dup.json()["message"]
    finally:
        api.app.dependency_overrides.clear()
