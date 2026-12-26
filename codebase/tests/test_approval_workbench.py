"""Tests for the multi-incident Approver Workbench and Analyst submit handoff."""

from pathlib import Path

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import CurrentUser, get_current_user


class _FakeApprovalRepo:
    def __init__(self) -> None:
        self.submitted: list[tuple] = []
        self.replans: list[tuple] = []

    def list_all_plans_with_details(self, limit: int = 60):
        return [
            {
                "plan_id": "PLAN-EVT001-V20",
                "incident_id": "EVT001",
                "version": 20,
                "status": "PENDING_APPROVAL",
                "strategy": "DELIVERY",
                "candidate_cost_inr": 4473000.0,
                "extra_cost_inr": 420000.0,
                "created_by": "analyst-1",
                "submitted_by": "analyst-1",
                "submitted_by_email": "analyst@setuforge.local",
                "submitted_at": "2026-12-25T15:00:00+00:00",
                "submission_note": "Avoids 20% tariff on 88% volume.",
                "decision_note": "",
                "created_at": "2026-12-25T14:55:00+00:00",
                "allocations": [
                    {"offer_id": "OF1", "supplier_id": "S03", "component_id": "C01", "quantity_pieces": 1800}
                ],
                "validation": {"status": "VALID", "errors": [], "warnings": []},
            },
            {
                "plan_id": "PLAN-EVT002-V2",
                "incident_id": "EVT002",
                "version": 2,
                "status": "PENDING_APPROVAL",
                "strategy": "COST",
                "candidate_cost_inr": 1500000.0,
                "extra_cost_inr": 750000.0,
                "created_by": "analyst-1",
                "submitted_by": "analyst-1",
                "submitted_by_email": "analyst@setuforge.local",
                "submitted_at": "2026-12-25T14:00:00+00:00",
                "submission_note": "Emergency expedite.",
                "decision_note": "",
                "created_at": "2026-12-25T13:55:00+00:00",
                "allocations": [],
                "validation": {"status": "INVALID", "errors": ["candidate exceeds approver extra-cost authority"], "warnings": []},
            },
        ]

    def approval_authority(self, fallback: float) -> float:
        return 600000.0

    def select(self, table: str, columns: str = "*"):
        data = {
            "disruptions": [{"event_id": "EVT001", "title": "20% CN HS 8542 Tariff", "event_type": "TARIFF", "effective_from": "2026-11-15"}],
            "sales_orders": [{"order_id": "O1", "customer_id": "CU1", "plant_id": "PL01", "due_date": "2026-11-23", "status": "OPEN"}],
            "sales_order_lines": [{"order_id": "O1", "product_id": "P1", "quantity": 1000, "unit_revenue_inr": 10000}],
            "customers": [{"customer_id": "CU1", "priority": "CRITICAL"}],
            "products": [{"product_id": "P1", "contribution_margin_rate": 0.25}],
            "plants": [{"plant_id": "PL01", "name": "Pune Assembly", "city": "Pune", "production_days": 3}],
            "components": [{"component_id": "C01", "name": "Control MCU", "hs_code": "8542"}],
            "suppliers": [{"supplier_id": "S03", "name": "Sahyadri", "country_code": "IN", "on_time_rate": 0.95, "active": 1}],
            "supplier_offers": [{"offer_id": "OF1", "supplier_id": "S03", "component_id": "C01", "plant_id": "PL01", "mode": "REGULAR", "currency": "INR", "price_per_quote_unit": 100, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 5, "expected_arrival_date": "2026-11-10", "import_date": "2026-11-10"}],
            "fx_rates": [{"from_currency": "INR", "to_currency": "INR", "rate": 1.0}],
            "tariff_policies": [],
            "v_supplier_historical_reliability": [{"supplier_id": "S03", "historical_otd_pct": 65.7}],
        }
        return data.get(table, [])

    def submit_plan_for_approval(self, plan_id: str, actor_id: str, actor_email: str, note: str = ""):
        self.submitted.append((plan_id, actor_id, actor_email, note))
        return {"plan_id": plan_id, "status": "PENDING_APPROVAL", "submission_note": note}

    def request_plan_replan(self, plan_id: str, actor_id: str, note: str):
        self.replans.append((plan_id, actor_id, note))
        return {"plan_id": plan_id, "status": "REPLAN_REQUESTED", "decision_note": note}


class _FakeOpsRepo:
    def affected_components(self, event_id: str):
        return ["C01"] if event_id == "EVT001" else []

    def open_order_requirements(self, component_ids):
        if "C01" not in component_ids:
            return []
        return [
            {
                "order_id": "O1",
                "customer_id": "CU1",
                "customer_priority": "CRITICAL",
                "plant_id": "PL01",
                "component_id": "C01",
                "required_pieces": 2000,
                "due_date": "2026-11-23",
                "production_days": 3,
                "status": "OPEN",
            }
        ]

    def inventory(self, component_ids):
        return [{"plant_id": "PL01", "component_id": "C01", "available_pieces": 200}]

    def confirmed_inbound(self, component_ids):
        return []


def test_approvals_queue_enforces_roles_and_hydrates_real_facts(monkeypatch):
    """Only APPROVER/ADMIN can access GET /approvals/queue and receive non-zero impact metrics."""

    fake_repo = _FakeApprovalRepo()
    monkeypatch.setattr(api, "repository", fake_repo)
    monkeypatch.setattr(api, "operations_repository", _FakeOpsRepo())
    client = TestClient(api.app)
    try:
        for role in ("VIEWER", "ANALYST"):
            api.app.dependency_overrides[get_current_user] = lambda r=role: CurrentUser(user_id=f"u-{r}", email=f"{r}@ex.com", role=r)
            assert client.get("/approvals/queue").status_code == 403

        for role in ("APPROVER", "ADMIN"):
            api.app.dependency_overrides[get_current_user] = lambda r=role: CurrentUser(user_id=f"u-{r}", email=f"{r}@ex.com", role=r)
            res = client.get("/approvals/queue")
            assert res.status_code == 200
            body = res.json()
            assert body["summary"]["pending_count"] == 2
            assert body["summary"]["within_cap_count"] == 1
            assert body["summary"]["over_cap_count"] == 1
            assert body["summary"]["approved_count"] == 0
            assert body["summary"]["revenue_protected_inr"] == 0.0
            assert body["summary"]["protected_orders"] == 0
            assert body["summary"]["protected_critical_orders"] == 0
            assert body["summary"]["pending_revenue_inr"] == 10000000.0
            assert body["summary"]["pending_orders"] == 1
            assert body["summary"]["pending_critical_orders"] == 1
            assert body["summary"]["exposed_orders"] == 1
            assert body["summary"]["critical_orders"] == 1
            evt1 = next(i for i in body["items"] if i["incident_id"] == "EVT001")
            assert evt1["strategy"] == "DELIVERY"
            assert evt1["impact"]["affected_orders"] == 1
            assert evt1["impact"]["shortfall_pieces"] == 1800
            assert evt1["extra_cost_inr"] == 420000.0
            assert evt1["guardrails"]["otd_warnings"] == ["S03 (65.7%)"]
    finally:
        api.app.dependency_overrides.clear()


def test_submit_and_replan_endpoints_enforce_roles(monkeypatch):
    """ANALYST can submit a plan; only APPROVER/ADMIN can request a re-plan."""

    fake_repo = _FakeApprovalRepo()
    monkeypatch.setattr(api, "repository", fake_repo)
    client = TestClient(api.app)
    try:
        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="v1", email="v@ex.com", role="VIEWER")
        assert client.post("/plans/PLAN-1/submit", json={"note": "ready"}).status_code == 403

        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="a1", email="a@ex.com", role="ANALYST")
        sub = client.post("/plans/PLAN-1/submit", json={"note": "Meets cutoff within cap"})
        assert sub.status_code == 200
        assert sub.json()["item"]["status"] == "PENDING_APPROVAL"
        assert client.post("/plans/PLAN-1/replan", json={"note": "Please lower cost"}).status_code == 403

        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="p1", email="p@ex.com", role="APPROVER")
        rep = client.post("/plans/PLAN-1/replan", json={"note": "Evaluate non-CN alternatives"})
        assert rep.status_code == 200
        assert rep.json()["item"]["status"] == "REPLAN_REQUESTED"
    finally:
        api.app.dependency_overrides.clear()


def test_migration_and_frontend_approval_workbench_wiring():
    """Migrations and index.html must expose the approval queue and submit handoff."""

    for rel in ("codebase/migrations/004_approval_queue.sql", "codebase/migrations/001_runtime.sql"):
        sql = Path(rel).read_text(encoding="utf-8")
        assert "PENDING_APPROVAL" in sql
        assert "submission_note" in sql
        assert "extra_cost_inr" in sql

    html = Path("codebase/frontend/index.html").read_text(encoding="utf-8")
    for token in (
        'id="screen-approvals"',
        "loadApprovalQueue(",
        "submitPlanForApproval(",
        "requestPlanReplan(",
        "/approvals/queue",
    ):
        assert token in html


def test_approvals_summary_counts_approved_revenue_separately_from_pending(monkeypatch):
    """revenue_protected_inr sums APPROVED plans (deduped by incident); pending exposure stays separate."""

    class _ApprovedAndPendingRepo(_FakeApprovalRepo):
        def list_all_plans_with_details(self, limit: int = 60):
            base = super().list_all_plans_with_details(limit)
            return [
                {
                    **base[0],
                    "plan_id": "PLAN-EVT001-V21",
                    "version": 21,
                    "status": "APPROVED",
                },
                {
                    **base[0],
                    "plan_id": "PLAN-EVT001-V22",
                    "version": 22,
                    "status": "APPROVED",
                },
                base[0],
            ]

    monkeypatch.setattr(api, "repository", _ApprovedAndPendingRepo())
    monkeypatch.setattr(api, "operations_repository", _FakeOpsRepo())
    client = TestClient(api.app)
    try:
        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="u-app", email="approver@ex.com", role="APPROVER"
        )
        res = client.get("/approvals/queue")
        assert res.status_code == 200
        summary = res.json()["summary"]
        assert summary["approved_count"] == 2
        assert summary["revenue_protected_inr"] == 10000000.0
        assert summary["protected_orders"] == 1
        assert summary["protected_critical_orders"] == 1
        assert summary["pending_count"] == 1
        assert summary["pending_revenue_inr"] == 10000000.0
        assert summary["pending_orders"] == 1
        assert summary["pending_critical_orders"] == 1
    finally:
        api.app.dependency_overrides.clear()


def test_approvals_queue_emits_applied_tariff_for_pre_tariff_offer(monkeypatch):
    """Pre-tariff OF002 (2026-11-11) must report tariff_rate=0.0, post-tariff OF001 0.2."""

    from setuforge_app.approvals import build_approval_queue
    from setuforge_app.config import Settings

    class _TariffRepo(_FakeApprovalRepo):
        def list_all_plans_with_details(self, limit: int = 60):
            return [{
                "plan_id": "PLAN-TARIFF",
                "incident_id": "EVT001",
                "version": 1,
                "status": "PENDING_APPROVAL",
                "allocations": [
                    {"offer_id": "OF001", "supplier_id": "S01", "component_id": "C01", "quantity_pieces": 500},
                    {"offer_id": "OF002", "supplier_id": "S01", "component_id": "C01", "quantity_pieces": 500},
                ],
                "validation": {"status": "VALID", "errors": [], "warnings": []},
            }]

        def select(self, table: str, columns: str = "*"):
            if table == "suppliers":
                return [{"supplier_id": "S01", "name": "EastBridge", "country_code": "CN", "on_time_rate": 0.94, "active": 1}]
            if table == "tariff_policies":
                return [{"policy_id": "POL-NEW", "origin_country": "CN", "hs_code": "8542", "rate": 0.2, "effective_from": "2026-11-15", "effective_until": ""}]
            if table == "supplier_offers":
                return [
                    {"offer_id": "OF001", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "mode": "REGULAR", "currency": "INR", "price_per_quote_unit": 500, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 30, "expected_arrival_date": "2026-11-18", "import_date": "2026-11-17"},
                    {"offer_id": "OF002", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "mode": "EXPEDITE", "currency": "INR", "price_per_quote_unit": 500, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 100, "expected_arrival_date": "2026-11-12", "import_date": "2026-11-11"},
                ]
            return super().select(table, columns)

    settings = Settings(_env_file=None, business_snapshot_date="2026-11-02", openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    payload = build_approval_queue(_TariffRepo(), _FakeOpsRepo(), settings)
    allocs = {a["offer_id"]: a for a in payload["items"][0]["allocations"]}
    assert allocs["OF002"]["tariff_rate"] == 0.0
    assert allocs["OF001"]["tariff_rate"] == 0.2
