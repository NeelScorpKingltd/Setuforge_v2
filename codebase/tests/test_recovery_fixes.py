"""Regression tests for the 5 MVP recovery-flow bug fixes."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import CurrentUser, get_current_user
from setuforge_app.config import Settings
from setuforge_app.graph import build_workflow_graph
from setuforge_app.planner import CandidatePlanner


def test_valid_incident_with_allocations_routes_to_human_required(monkeypatch):
    """Valid incident plans that allocate supply must still stop at HUMAN_REQUIRED."""

    from setuforge_app import graph as graph_mod

    class _FakeRepo:
        client = object()

        def select(self, table: str, columns: str = "*"):
            if table == "disruptions":
                return [{"event_id": "EVT001", "title": "Tariff shock"}]
            return []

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
                    "expected_arrival_date": "2026-11-10",
                    "valid_until": "2026-11-30",
                    "tariff_rate": 0.0,
                    "fx_rate": 1.0,
                }
            ]

    monkeypatch.setattr(graph_mod, "SupabaseRepository", lambda _s: _FakeRepo())
    monkeypatch.setattr(graph_mod, "SupabaseOperationsRepository", _FakeOpsRepo)
    settings = Settings(_env_file=None, openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    compiled = build_workflow_graph(settings)
    result = asyncio.run(compiled.ainvoke({"operation": "INCIDENT", "incident_id": "EVT001"}))
    assert result["validation"]["status"] == "VALID"
    assert result["proposal"]["allocations"]
    assert result["route"] == "HUMAN_REQUIRED"


def test_alternative_plans_persist_with_their_own_validation(monkeypatch):
    """POST /workflow/run must pass each alternative's own validation to persist_plan."""

    persisted: list[tuple[str, dict]] = []

    class _FakeWorkflowGraph:
        async def ainvoke(self, state):
            return {
                "route": "HUMAN_REQUIRED",
                "investigation": {},
                "impact": {"affected_orders": ["O1"], "shortfall": {"PL01:C01": 100}},
                "proposal": {"plan_id": "PLAN-EVT001-V1", "version": 1, "allocations": [{"offer_id": "OF1"}]},
                "alternatives": [
                    {
                        "plan_id": "PLAN-EVT001-V2",
                        "version": 2,
                        "allocations": [{"offer_id": "OF2"}],
                        "validation": {"status": "VALID", "errors": [], "warnings": []},
                    }
                ],
                "validation": {"status": "ESCALATE", "errors": ["exceeds authority"], "warnings": []},
                "answer": "Human approval required.",
            }

    class _FakeRepo:
        client = object()

        def incident_statuses(self):
            return {}

        def start_workflow_run(self, operation, incident_id, actor_id):
            return "run-1"

        def append_workflow_trace(self, run_id, step_name, status, summary):
            pass

        def finish_workflow_run(self, run_id, status, route="", error_code=None):
            pass

        def next_plan_version(self, incident_id: str) -> int:
            return 10

        def persist_plan(self, incident_id, event_id, snapshot_date, plan, validation, actor_id):
            persisted.append((plan["plan_id"], validation))
            return {"plan_id": plan["plan_id"], "status": "OK"}

    monkeypatch.setattr(api, "assistant_graph", _FakeWorkflowGraph())
    monkeypatch.setattr(api, "repository", _FakeRepo())
    api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", email="a@example.com", role="ANALYST")
    try:
        client = TestClient(api.app)
        response = client.post("/workflow/run?incident_id=EVT001")
        assert response.status_code == 200
        assert persisted[0][0] == "PLAN-EVT001-V10"
        assert persisted[0][1]["status"] == "ESCALATE"
        assert persisted[1][0] == "PLAN-EVT001-V11"
        assert persisted[1][1]["status"] == "VALID"
        assert persisted[1][1]["errors"] == []
    finally:
        api.app.dependency_overrides.clear()


def test_planner_decrements_shared_supplier_capacity_across_components():
    """Shared supplier spare capacity must not be double-counted across C01 and C02."""

    fake_ops = SimpleNamespace(
        candidate_offers=lambda event_id, component_ids: [
            {
                "offer_id": "OF-C01",
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "price_per_quote_unit": 10.0,
                "pieces_per_quote_unit": 1,
                "freight_per_piece_inr": 0.0,
                "currency": "INR",
                "moq_pieces": 100,
                "order_multiple_pieces": 100,
                "offer_cap_pieces": 5000,
                "supplier_capacity_pieces": 5000,
                "supplier_active": 1,
                "qualification_valid": 1,
                "expected_arrival_date": "2026-11-10",
                "valid_until": "2026-11-30",
                "tariff_rate": 0.0,
                "fx_rate": 1.0,
            },
            {
                "offer_id": "OF-C02",
                "supplier_id": "S01",
                "component_id": "C02",
                "plant_id": "PL01",
                "price_per_quote_unit": 10.0,
                "pieces_per_quote_unit": 1,
                "freight_per_piece_inr": 0.0,
                "currency": "INR",
                "moq_pieces": 100,
                "order_multiple_pieces": 100,
                "offer_cap_pieces": 5000,
                "supplier_capacity_pieces": 5000,
                "supplier_active": 1,
                "qualification_valid": 1,
                "expected_arrival_date": "2026-11-10",
                "valid_until": "2026-11-30",
                "tariff_rate": 0.0,
                "fx_rate": 1.0,
            },
        ]
    )
    planner = CandidatePlanner(fake_ops, snapshot_date="2026-11-02")
    proposal = planner.propose(
        "EVT001",
        shortfall={"PL01:C01": 4000, "PL01:C02": 4000},
        deadlines={"O1": "2026-11-20"},
    )
    by_comp = {row["component_id"]: row["quantity_pieces"] for row in proposal.allocations}
    assert by_comp["C01"] == 4000
    assert by_comp["C02"] == 1000
    assert sum(row["quantity_pieces"] for row in proposal.allocations if row["supplier_id"] == "S01") == 5000


def test_approve_plan_migration_fixes_present():
    """Both runtime migration files must cast valid_until and scope capacity to reservations + plan."""

    for rel_path in ("codebase/migrations/001_runtime.sql", "codebase/migrations/003_fix_approve_plan_rpc.sql"):
        sql = Path(rel_path).read_text(encoding="utf-8")
        assert "so.valid_until::date" in sql
        assert "where pa.plan_id = p_plan_id" in sql
        assert "from reservations r" in sql
        assert "current supplier capacity is insufficient" in sql


def test_incident_lifecycle_migration_present():
    """005_incident_lifecycle.sql and 001_runtime.sql must enforce PLAN_APPROVED, SUPERSEDED, and single approval."""

    for rel_path in ("codebase/migrations/001_runtime.sql", "codebase/migrations/005_incident_lifecycle.sql"):
        sql = Path(rel_path).read_text(encoding="utf-8")
        assert "PLAN_APPROVED" in sql
        assert "SUPERSEDED" in sql
        assert "incident already has an approved recovery plan" in sql
