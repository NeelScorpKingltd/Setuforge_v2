"""Tests for the v2 Overview control-room analytics and /dashboard payload."""

from pathlib import Path

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import CurrentUser, get_current_user
from setuforge_app.config import Settings
from setuforge_app.overview import build_overview_payload


class _FakeRepo:
    """In-memory multi-plant snapshot matching setuforge_v2 semantics."""

    def __init__(self, resolved_ids: set[str] | None = None) -> None:
        self._resolved = resolved_ids or set()
        self._tables = {
            "plants": [
                {"plant_id": "PL01", "name": "Pune Assembly", "city": "Pune", "production_days": 3},
                {"plant_id": "PL02", "name": "Noida Assembly", "city": "Noida", "production_days": 3},
                {"plant_id": "PL03", "name": "Chennai Assembly", "city": "Chennai", "production_days": 4},
            ],
            "customers": [
                {"customer_id": "CU01", "priority": "CRITICAL"},
                {"customer_id": "CU02", "priority": "NORMAL"},
            ],
            "components": [
                {"component_id": "C01", "name": "Control MCU", "hs_code": "8542"},
                {"component_id": "C02", "name": "Power Management IC", "hs_code": "8542"},
                {"component_id": "C03", "name": "Resistor Pack", "hs_code": "8533"},
            ],
            "products": [
                {"product_id": "P01", "unit_revenue_inr": 10000, "contribution_margin_rate": 0.25},
                {"product_id": "P02", "unit_revenue_inr": 5000, "contribution_margin_rate": 0.20},
            ],
            "bom": [
                # P01 uses BOTH C01 and C02 (tests BOM fan-out deduplication).
                {"product_id": "P01", "component_id": "C01", "pieces_per_product": 2},
                {"product_id": "P01", "component_id": "C02", "pieces_per_product": 1},
                {"product_id": "P02", "component_id": "C03", "pieces_per_product": 1},
            ],
            "sales_orders": [
                {"order_id": "O1", "customer_id": "CU01", "plant_id": "PL01", "due_date": "2026-11-23", "status": "OPEN"},
                {"order_id": "O2", "customer_id": "CU02", "plant_id": "PL02", "due_date": "2026-11-25", "status": "OPEN"},
                {"order_id": "O3", "customer_id": "CU02", "plant_id": "PL03", "due_date": "2026-11-28", "status": "OPEN"},
            ],
            "sales_order_lines": [
                {"order_id": "O1", "product_id": "P01", "quantity": 4000, "unit_revenue_inr": 10000},
                {"order_id": "O2", "product_id": "P02", "quantity": 100, "unit_revenue_inr": 5000},
                {"order_id": "O3", "product_id": "P02", "quantity": 100, "unit_revenue_inr": 5000},
            ],
            "inventory": [
                {"plant_id": "PL01", "component_id": "C01", "on_hand_pieces": 1300, "reserved_elsewhere_pieces": 50, "quarantine_pieces": 50},
                {"plant_id": "PL01", "component_id": "C02", "on_hand_pieces": 600, "reserved_elsewhere_pieces": 0, "quarantine_pieces": 0},
                {"plant_id": "PL02", "component_id": "C03", "on_hand_pieces": 500, "reserved_elsewhere_pieces": 0, "quarantine_pieces": 0},
                {"plant_id": "PL03", "component_id": "C03", "on_hand_pieces": 500, "reserved_elsewhere_pieces": 0, "quarantine_pieces": 0},
            ],
            "inbound_shipments": [
                {"supplier_id": "S01", "plant_id": "PL01", "component_id": "C01", "quantity_pieces": 800, "status": "CONFIRMED"},
                {"supplier_id": "S01", "plant_id": "PL01", "component_id": "C02", "quantity_pieces": 400, "status": "CONFIRMED"},
                {"supplier_id": "S02", "plant_id": "PL01", "component_id": "C01", "quantity_pieces": 150, "status": "PENDING"},
                {"supplier_id": "S03", "plant_id": "PL01", "component_id": "C01", "quantity_pieces": 50, "status": "CANCELLED"},
            ],
            "suppliers": [
                {"supplier_id": "S01", "name": "EastBridge", "country_code": "CN", "on_time_rate": 0.94, "active": 1},
                {"supplier_id": "S02", "name": "Mekong", "country_code": "VN", "on_time_rate": 0.88, "active": 1},
                {"supplier_id": "S03", "name": "Sahyadri", "country_code": "IN", "on_time_rate": 0.95, "active": 1},
                {"supplier_id": "S04", "name": "Dakshin", "country_code": "IN", "on_time_rate": 0.97, "active": 1},
            ],
            "supplier_capacity": [
                {"supplier_id": "S01", "spare_pieces": 20000},
                {"supplier_id": "S02", "spare_pieces": 2500},
                {"supplier_id": "S03", "spare_pieces": 1800},
                {"supplier_id": "S04", "spare_pieces": 3000},
            ],
            "supplier_offers": [
                {"offer_id": "OF1", "supplier_id": "S03", "component_id": "C01", "plant_id": "PL01", "offer_cap_pieces": 1800, "expected_arrival_date": "2026-11-10", "import_date": "2026-11-10", "valid_until": "2026-11-30"},
                {"offer_id": "OF2", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "offer_cap_pieces": 1000, "expected_arrival_date": "2026-11-12", "import_date": "2026-11-11", "valid_until": "2026-11-30"},
                {"offer_id": "OF3", "supplier_id": "S02", "component_id": "C01", "plant_id": "PL01", "offer_cap_pieces": 2500, "expected_arrival_date": "2026-11-16", "import_date": "2026-11-15", "valid_until": "2026-11-30"},
                {"offer_id": "OF4", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "offer_cap_pieces": 10000, "expected_arrival_date": "2026-11-18", "import_date": "2026-11-17", "valid_until": "2026-11-30"},
                {"offer_id": "OF5", "supplier_id": "S04", "component_id": "C02", "plant_id": "PL01", "offer_cap_pieces": 3000, "expected_arrival_date": "2026-11-11", "import_date": "2026-11-11", "valid_until": "2026-11-30"},
            ],
            "tariff_policies": [
                {"policy_id": "POL-NEW", "origin_country": "CN", "destination_country": "IN", "hs_code": "8542", "rate": 0.2, "effective_from": "2026-11-15"},
            ],
            "disruptions": [
                {"event_id": "EVT001", "event_type": "TARIFF", "title": "20% tariff CN HS 8542", "policy_id": "POL-NEW", "effective_from": "2026-11-15"},
            ],
            "supplier_messages": [
                {"supplier_id": "S01", "component_id": "C01", "subject": "Early dispatch window", "received_at": "2026-11-02T07:30:00+05:30"},
            ],
            "v_supplier_historical_reliability": [
                {"supplier_id": "S01", "po_count": 100, "historical_otd_pct": 75.8, "historical_reject_pct": 0.3},
                {"supplier_id": "S02", "po_count": 100, "historical_otd_pct": 74.6, "historical_reject_pct": 0.3},
                {"supplier_id": "S03", "po_count": 100, "historical_otd_pct": 65.7, "historical_reject_pct": 0.2},
                {"supplier_id": "S04", "po_count": 100, "historical_otd_pct": 68.7, "historical_reject_pct": 0.4},
            ],
            "plans": [
                {"plan_id": "PL1", "status": "PROPOSED"},
                {"plan_id": "PL2", "status": "APPROVED"},
            ],
            "approvals": [{"approval_id": 1}],
            "notifications": [{"status": "PENDING"}],
            "workflow_runs": [{"run_id": "r1"}],
        }

    def select(self, table: str, columns: str = "*"):
        return list(self._tables.get(table, []))

    def count(self, table: str, filters=None):
        rows = self._tables.get(table, [])
        if filters:
            rows = [row for row in rows if all(row.get(k) == v for k, v in filters.items())]
        return len(rows)

    def select_where(self, table: str, columns: str, filters=None, limit: int = 25):
        rows = self._tables.get(table, [])
        if filters:
            rows = [row for row in rows if all(row.get(k) == v for k, v in filters.items())]
        return rows[:limit]

    def incident_statuses(self):
        return {inc_id: {"status": "RESOLVED"} for inc_id in self._resolved}

    def approval_authority(self, fallback: float) -> float:
        return 600000.0


def test_overview_deduplicates_exposure_and_monitors_all_three_plants():
    """Revenue/margin must not double-count BOM rows; all 3 plants must be reported."""

    settings = Settings(_env_file=None, business_snapshot_date="2026-11-02", extra_cost_authority_inr=600000)
    ov = build_overview_payload(_FakeRepo(), settings)

    k = ov["kpis"]
    assert k["revenue_at_risk_inr"] == 40000000
    assert k["margin_at_risk_inr"] == 10000000
    assert k["exposed_orders"] == 1
    assert k["exposed_critical_orders"] == 1
    assert k["net_shortfall_pieces"] == 9000
    assert k["monitored_plants"] == 3
    assert k["soonest_tariff_days"] == 13
    assert k["plans_pending"] == 1
    assert k["plans_approved"] == 1

    assert [(p["plant_id"], p["short_skus"]) for p in ov["plants"]] == [
        ("PL01", 2),
        ("PL02", 0),
        ("PL03", 0),
    ]

    by_comp = {row["component_id"]: row for row in ov["shortfalls"]}
    assert by_comp["C01"]["tariff_free_cap_pieces"] == 5300
    assert by_comp["C01"]["exposed_pieces"] == 700
    assert by_comp["C02"]["tariff_free_cap_pieces"] == 3000
    assert by_comp["C02"]["status_label"] == "Domestic covered"

    suppliers = {row["supplier_id"]: row for row in ov["impacted_suppliers"]}
    assert suppliers["S01"]["category"] == "TARIFF_HIT"
    assert suppliers["S02"]["category"] == "RECOVERY_ALT"
    assert suppliers["S03"]["reliability_warning"] is True
    assert suppliers["S04"]["reliability_warning"] is True
    assert suppliers["S02"]["reliability_warning"] is False


def test_overview_excludes_resolved_incidents():
    """Resolved incidents must not remain in active_incidents."""

    settings = Settings(_env_file=None, business_snapshot_date="2026-11-02")
    ov = build_overview_payload(_FakeRepo(resolved_ids={"EVT001"}), settings)
    assert ov["kpis"]["active_incidents_count"] == 0
    assert ov["active_incidents"] == []


def test_dashboard_endpoint_preserves_legacy_keys_and_adds_overview(monkeypatch):
    """GET /dashboard must remain backwards compatible while adding overview."""

    fake_repo = _FakeRepo()
    monkeypatch.setattr(api, "repository", fake_repo)
    api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(user_id="u1", email="a@example.com", role="ANALYST")
    try:
        client = TestClient(api.app)
        response = client.get("/dashboard")
        assert response.status_code == 200
        body = response.json()
        for key in ("snapshot_date", "counts", "disruptions", "open_orders", "inventory", "supplier_offers", "inbound_shipments", "overview"):
            assert key in body
        assert body["overview"]["kpis"]["monitored_plants"] == 3
    finally:
        api.app.dependency_overrides.clear()


def test_frontend_contains_v2_overview_controls():
    """Overview UI must include active-incident drill-down, plant & supplier filters, and governance."""

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    for token in (
        'id="activeIncidentsBanner"',
        'id="plantFilterPills"',
        'id="supplierFilterPills"',
        'id="impactedSuppliersList"',
        'id="governanceStats"',
        "openIncidentFromOverview(",
    ):
        assert token in html
