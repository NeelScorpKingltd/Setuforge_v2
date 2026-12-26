"""Tests for the enriched, full-coverage Live Data Explorer endpoint and UI."""

from pathlib import Path

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import CurrentUser, get_current_user


class _FakeLiveDataRepo:
    client = object()

    def select(self, table: str, columns: str = "*"):
        data = {
            "plants": [
                {"plant_id": "PL01", "name": "Pune Assembly", "city": "Pune", "production_days": 3},
                {"plant_id": "PL02", "name": "Noida Assembly", "city": "Noida", "production_days": 3},
            ],
            "components": [
                {"component_id": "C01", "name": "Control MCU", "hs_code": "8542"},
            ],
            "suppliers": [
                {"supplier_id": "S01", "name": "EastBridge", "country_code": "CN", "on_time_rate": 0.94, "quality_pass_rate": 0.96, "active": 1},
            ],
            "customers": [
                {"customer_id": "CU1", "name": "Bharat Motors", "priority": "CRITICAL"},
            ],
            "sales_orders": [
                {"order_id": "SO1", "customer_id": "CU1", "plant_id": "PL01", "due_date": "2026-11-23", "status": "OPEN"},
                {"order_id": "SO2", "customer_id": "CU1", "plant_id": "PL02", "due_date": "2026-11-24", "status": "OPEN"},
                {"order_id": "SO3", "customer_id": "CU1", "plant_id": "PL01", "due_date": "2026-11-25", "status": "CLOSED"},
            ],
            "sales_order_lines": [
                {"order_id": "SO1", "product_id": "P1", "quantity": 100, "unit_revenue_inr": 5000},
                {"order_id": "SO2", "product_id": "P1", "quantity": 50, "unit_revenue_inr": 5000},
            ],
            "inventory": [
                {"plant_id": "PL01", "component_id": "C01", "on_hand_pieces": 1400, "reserved_elsewhere_pieces": 150, "quarantine_pieces": 50, "as_of": "2026-11-02"},
            ],
            "supplier_offers": [
                {"offer_id": "OF001", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "mode": "REGULAR", "currency": "INR", "price_per_quote_unit": 500, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 30, "moq_pieces": 100, "offer_cap_pieces": 10000, "import_date": "2026-11-17", "expected_arrival_date": "2026-11-18"},
                {"offer_id": "OF002", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "mode": "EXPEDITE", "currency": "INR", "price_per_quote_unit": 500, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 100, "moq_pieces": 100, "offer_cap_pieces": 1000, "import_date": "2026-11-11", "expected_arrival_date": "2026-11-12"},
            ],
            "inbound_shipments": [
                {"inbound_id": "INB1", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "quantity_pieces": 800, "expected_arrival_date": "2026-11-05", "import_date": "2026-11-04", "status": "CONFIRMED", "updated_at": "2026-11-02T08:00:00+05:30"},
                {"inbound_id": "INB2", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL02", "quantity_pieces": 200, "expected_arrival_date": "2026-11-08", "import_date": "2026-11-07", "status": "PENDING", "updated_at": "2026-11-02T08:00:00+05:30"},
            ],
            "disruptions": [
                {"event_id": "EVT001", "title": "20% CN HS 8542 tariff", "event_type": "TARIFF", "effective_from": "2026-11-15", "policy_id": "POL-NEW"},
            ],
            "tariff_policies": [
                {"policy_id": "POL-NEW", "origin_country": "CN", "hs_code": "8542", "rate": 0.2, "effective_from": "2026-11-15", "effective_until": ""},
            ],
            "fx_rates": [{"from_currency": "INR", "to_currency": "INR", "rate": 1.0}],
            "supplier_capacity": [{"supplier_id": "S01", "spare_pieces": 20000}],
            "qualifications": [{"supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "status": "APPROVED"}],
            "v_supplier_historical_reliability": [{"supplier_id": "S01", "historical_otd_pct": 75.0}],
            "plans": [{"plan_id": "PLAN-EVT001-V22", "incident_id": "EVT001", "status": "APPROVED"}],
            "reservations": [{"plan_id": "PLAN-EVT001-V22", "offer_id": "OF002", "component_id": "C01", "quantity_pieces": 1000}],
        }
        return data.get(table, [])

    def incident_statuses(self):
        return {"EVT001": {"status": "PLAN_APPROVED"}}


def test_live_data_endpoint_auth_and_enriched_calculations(monkeypatch):
    """GET /live-data requires auth and computes full counts, usable stock, tariff labels, and remaining capacity."""

    api.app.dependency_overrides.clear()
    client = TestClient(api.app)
    assert client.get("/live-data").status_code == 401

    monkeypatch.setattr(api, "repository", _FakeLiveDataRepo())
    api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", email="v@ex.com", role="VIEWER")
    try:
        res = client.get("/live-data")
        assert res.status_code == 200
        body = res.json()
        s = body["summary"]
        assert s["open_orders_count"] == 2
        assert s["critical_orders_count"] == 2
        assert s["total_usable_pieces"] == 1200
        assert s["supplier_offers_count"] == 2
        assert s["inbound_confirmed_count"] == 1
        assert s["inbound_pending_count"] == 1
        assert s["reserved_pieces"] == 1000

        assert body["inventory"][0]["usable_pieces"] == 1200
        assert body["open_orders"][0]["order_revenue_inr"] == 500000.0
        assert body["open_orders"][0]["production_deadline"] == "2026-11-20"

        offers = {o["offer_id"]: o for o in body["supplier_offers"]}
        assert offers["OF002"]["tariff_label"] == "Pre-tariff"
        assert offers["OF002"]["landed_cost_inr"] == 600.0
        assert offers["OF001"]["tariff_label"] == "+20%"
        assert offers["OF001"]["landed_cost_inr"] == 630.0

        sup = body["suppliers_capacity"][0]
        assert sup["reserved_pieces"] == 1000
        assert sup["remaining_capacity"] == 19000
        assert sup["otd_gap_warning"] is True
        assert body["disruptions"][0]["status"] == "PLAN_APPROVED"
        assert body["disruptions"][0]["approved_plan_id"] == "PLAN-EVT001-V22"
    finally:
        api.app.dependency_overrides.clear()


def test_frontend_live_data_explorer_wiring():
    """index.html must expose the tabbed Live Data Explorer with search, sort, filters, and CSV export."""

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    for token in (
        "/live-data",
        "loadLiveData(",
        "setLiveDataTab(",
        "exportLiveDataCsv(",
        'id="ldSearch"',
        'id="ldTabs"',
    ):
        assert token in html


def test_missing_eur_fx_never_defaults_to_one_in_live_data_or_approvals():
    """Missing non-INR FX must surface landed_cost_inr/unit_cost_inr as None with fx_missing=True."""

    from setuforge_app.approvals import build_approval_queue
    from setuforge_app.config import Settings
    from setuforge_app.live_data import build_live_data_payload

    class _MissingEurRepo(_FakeLiveDataRepo):
        def select(self, table: str, columns: str = "*"):
            if table == "supplier_offers":
                return [
                    {"offer_id": "OF003", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "mode": "REGULAR", "currency": "EUR", "price_per_quote_unit": 7, "pieces_per_quote_unit": 1, "freight_per_piece_inr": 20, "moq_pieces": 100, "offer_cap_pieces": 2500, "import_date": "2026-11-15", "expected_arrival_date": "2026-11-16"},
                ]
            if table == "fx_rates":
                return [{"from_currency": "EUR", "to_currency": "INR", "rate": 90.0, "valid_on": "2026-10-01"}]
            return super().select(table, columns)

        def list_all_plans_with_details(self, limit: int = 60):
            return [{
                "plan_id": "PLAN-EUR-1",
                "incident_id": "EVT001",
                "version": 1,
                "status": "PENDING_APPROVAL",
                "allocations": [{"offer_id": "OF003", "supplier_id": "S01", "component_id": "C01", "quantity_pieces": 500}],
                "validation": {"status": "ESCALATE", "errors": ["OF003: missing FX rate for EUR to INR"], "warnings": []},
            }]

    class _StubOps:
        def disruption(self, _e):
            return []

        def affected_components(self, _e):
            return []

    settings = Settings(_env_file=None, business_snapshot_date="2026-11-02", openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    repo = _MissingEurRepo()

    live = build_live_data_payload(repo, settings)
    assert live["supplier_offers"][0]["landed_cost_inr"] is None
    assert live["supplier_offers"][0]["fx_missing"] is True

    queue = build_approval_queue(repo, _StubOps(), settings)
    alloc = queue["items"][0]["allocations"][0]
    assert alloc["unit_cost_inr"] is None
    assert alloc["estimated_cost_inr"] is None
    assert alloc["fx_missing"] is True
