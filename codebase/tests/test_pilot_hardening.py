"""Tests for Pilot Hardening (row locks, RLS/RPC hardening, per-component deadlines, executive override)."""

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.approvals import build_approval_queue
from setuforge_app.auth import CurrentUser, get_current_user
from setuforge_app.config import Settings
from setuforge_app.impact import ImpactCalculator
from setuforge_app.planner import CandidatePlanner
from setuforge_app.repositories import SQLiteOperationsRepository


def test_pilot_hardening_migrations_contain_locks_rls_and_revokes():
    """Both 006_pilot_hardening.sql and 001_runtime.sql must harden RPCs and enable RLS."""

    for rel in ("codebase/migrations/006_pilot_hardening.sql", "codebase/migrations/001_runtime.sql"):
        sql = Path(rel).read_text(encoding="utf-8").lower()
        assert "for update" in sql
        assert "set search_path = public" in sql
        assert "revoke all on function" in sql
        assert "enable row level security" in sql
        assert "p_allow_authority_override" in sql
    sql_006 = Path("codebase/migrations/006_pilot_hardening.sql").read_text(encoding="utf-8").lower()
    assert "security_invoker = true" in sql_006


def test_impact_calculator_emits_component_deadlines():
    repo = SQLiteOperationsRepository("data/setuforge_operations.db")
    impact = ImpactCalculator(repo).calculate("EVT001")
    assert "PL01:C01" in impact.component_deadlines
    assert "PL01:C02" in impact.component_deadlines


def test_planner_matches_offers_to_per_component_deadlines():
    """A tight deadline on PL01:C01 must not disqualify a timely offer for PL01:C02."""

    fake_ops = SimpleNamespace(
        candidate_offers=lambda _evt, _comps: [
            {
                "offer_id": "OF-C01",
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "price_per_quote_unit": 100.0,
                "pieces_per_quote_unit": 1,
                "freight_per_piece_inr": 0.0,
                "currency": "INR",
                "moq_pieces": 10,
                "order_multiple_pieces": 10,
                "offer_cap_pieces": 500,
                "supplier_capacity_pieces": 1000,
                "supplier_active": 1,
                "qualification_valid": 1,
                "expected_arrival_date": "2026-11-10",
                "valid_until": "2026-11-30",
                "tariff_rate": 0.0,
                "fx_rate": 1.0,
            },
            {
                "offer_id": "OF-C02-LATE-FOR-C01-OK-FOR-C02",
                "supplier_id": "S02",
                "component_id": "C02",
                "plant_id": "PL01",
                "price_per_quote_unit": 50.0,
                "pieces_per_quote_unit": 1,
                "freight_per_piece_inr": 0.0,
                "currency": "INR",
                "moq_pieces": 10,
                "order_multiple_pieces": 10,
                "offer_cap_pieces": 500,
                "supplier_capacity_pieces": 1000,
                "supplier_active": 1,
                "qualification_valid": 1,
                "expected_arrival_date": "2026-11-18",
                "valid_until": "2026-11-30",
                "tariff_rate": 0.0,
                "fx_rate": 1.0,
            },
        ]
    )
    planner = CandidatePlanner(fake_ops, snapshot_date="2026-11-02")
    proposal = planner.propose(
        "EVT001",
        shortfall={"PL01:C01": 100, "PL01:C02": 100},
        deadlines={"PL01:C01": "2026-11-12", "PL01:C02": "2026-11-25"},
    )
    chosen = {a["offer_id"] for a in proposal.allocations}
    assert chosen == {"OF-C01", "OF-C02-LATE-FOR-C01-OK-FOR-C02"}


def test_executive_override_requires_admin_and_justification_note(monkeypatch):
    """Only ADMIN with a >=10-char justification note can override extra-cost authority."""

    recorded: dict = {}

    class _FakeRepo:
        def approve_plan(self, plan_id, req, actor_id):
            recorded["req"] = req
            return {"plan_id": plan_id, "decision": req["decision"], "authority_override": req["override_authority"]}

        def record_plan_decision_note(self, plan_id, note):
            recorded["note"] = note

        def plan_incident(self, plan_id):
            return None

        def enqueue_notifications(self, rows):
            return 0

    monkeypatch.setattr(api, "repository", _FakeRepo())
    client = TestClient(api.app)
    try:
        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="p1", email="p@ex.com", role="APPROVER")
        res_403 = client.post(
            "/plans/PLAN-1/approve",
            json={
                "plan_version": 1,
                "decision": "APPROVE",
                "idempotency_key": "ovr-key-001",
                "note": "Urgent customer escalation",
                "override_authority": True,
            },
        )
        assert res_403.status_code == 403

        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="a1", email="admin@ex.com", role="ADMIN")
        res_400 = client.post(
            "/plans/PLAN-1/approve",
            json={
                "plan_version": 1,
                "decision": "APPROVE",
                "idempotency_key": "ovr-key-002",
                "note": "too short",
                "override_authority": True,
            },
        )
        assert res_400.status_code == 400

        res_200 = client.post(
            "/plans/PLAN-1/approve",
            json={
                "plan_version": 1,
                "decision": "APPROVE",
                "idempotency_key": "ovr-key-003",
                "note": "Board approved to protect Tier-1 EV launch",
                "override_authority": True,
            },
        )
        assert res_200.status_code == 200
        assert recorded["req"]["override_authority"] is True
        assert recorded["note"].startswith("[EXECUTIVE AUTHORITY OVERRIDE]")
    finally:
        api.app.dependency_overrides.clear()


def test_approval_queue_marks_can_executive_override_strictly():
    """can_executive_override is True ONLY when extra-cost authority is the sole error."""

    class _FakeQueueRepo:
        def list_all_plans_with_details(self, limit: int = 60):
            return [
                {
                    "plan_id": "P-AUTH-ONLY",
                    "incident_id": "EVT001",
                    "version": 1,
                    "status": "PENDING_APPROVAL",
                    "candidate_cost_inr": 4530000.0,
                    "extra_cost_inr": 690000.0,
                    "allocations": [],
                    "validation": {"status": "INVALID", "errors": ["candidate exceeds approver extra-cost authority"], "warnings": []},
                },
                {
                    "plan_id": "P-MULTI-ERR",
                    "incident_id": "EVT001",
                    "version": 2,
                    "status": "PENDING_APPROVAL",
                    "candidate_cost_inr": 4530000.0,
                    "extra_cost_inr": 690000.0,
                    "allocations": [],
                    "validation": {
                        "status": "INVALID",
                        "errors": ["candidate exceeds approver extra-cost authority", "OF1: qualification invalid at arrival"],
                        "warnings": [],
                    },
                },
            ]

        def approval_authority(self, fallback: float) -> float:
            return 600000.0

        def select(self, table: str, columns: str = "*"):
            return []

    settings = Settings(_env_file=None, openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    ops = SimpleNamespace(affected_components=lambda _e: [])
    payload = build_approval_queue(_FakeQueueRepo(), ops, settings)  # type: ignore[arg-type]
    by_id = {i["plan_id"]: i for i in payload["items"]}
    assert by_id["P-AUTH-ONLY"]["can_executive_override"] is True
    assert by_id["P-MULTI-ERR"]["can_executive_override"] is False


def test_commit_revalidation_migration_and_runtime_sql_sync():
    """007_commit_revalidation.sql and 001_runtime.sql must enforce all 4 commit-time checks."""

    root = Path(__file__).resolve().parents[1] / "migrations"
    for name in ("007_commit_revalidation.sql", "001_runtime.sql"):
        sql = (root / name).read_text(encoding="utf-8").lower()
        for token in (
            "inventory_snapshot jsonb",
            "business_settings where setting_key = 'extra_cost_authority_inr'",
            "moq_pieces",
            "mod(pa.quantity_pieces, so.order_multiple_pieces)",
            "sc.window_start::date <= so.expected_arrival_date::date",
            "left(sc.as_of, 10)::date",
            "usable inventory changed since plan creation; replan required",
            "set search_path = public",
            "to service_role",
        ):
            assert token in sql, f"Missing {token!r} in {name}"


def test_approve_plan_maps_commit_revalidation_errors_to_409(monkeypatch):
    """Commit-time RPC rejections must return HTTP 409 (not 503)."""

    errors = [
        "supplier capacity evidence is stale and requires reconfirmation",
        "usable inventory changed since plan creation; replan required",
        "current supplier capacity is insufficient",
        "plan facts changed or qualification is no longer valid",
        "stale or already committed plan version",
    ]
    client = TestClient(api.app)
    api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
        user_id="ap1", email="approver@example.com", role="APPROVER"
    )
    try:
        for err in errors:
            monkeypatch.setattr(api.repository, "approve_plan", lambda _p, _r, _a, msg=err: (_ for _ in ()).throw(RuntimeError(msg)))
            res = client.post(
                "/plans/PLAN-1/approve",
                json={"plan_version": 1, "decision": "APPROVE", "idempotency_key": f"k-{hash(err)}"},
            )
            assert res.status_code == 409, f"expected 409 for {err!r}, got {res.status_code}"
            assert res.json()["message"]
    finally:
        api.app.dependency_overrides.clear()
