import shutil
import sqlite3

from setuforge_app.impact import ImpactCalculator
from setuforge_app.models import PlanProposal
from setuforge_app.planner import CandidatePlanner
from setuforge_app.repositories import (
    SQLiteOperationsRepository,
    SupabaseOperationsRepository,
)
from setuforge_app.rules import pre_disruption_baseline_cost


def test_evt001_generates_a_traceable_draft_plan():
    repository = SQLiteOperationsRepository("data/setuforge_operations.db")
    impact = ImpactCalculator(repository).calculate("EVT001")
    proposal = CandidatePlanner(repository).propose("EVT001", impact.shortfall, impact.production_deadlines)
    assert proposal.plan_id == "PLAN-EVT001-V1"
    assert proposal.allocations
    assert proposal.candidate_cost_inr > 0


def test_evt001_cost_and_delivery_converge_with_true_baseline_and_pre_tariff_expedite():
    """OF002 imports pre-tariff (0%); COST and DELIVERY both total ₹43.73 L (+₹5.33 L)."""

    repository = SQLiteOperationsRepository("data/setuforge_operations.db")
    impact = ImpactCalculator(repository).calculate("EVT001")
    offers = {
        row["offer_id"]: row
        for row in repository.candidate_offers("EVT001", ["C01", "C02"])
    }
    assert offers["OF002"]["tariff_rate"] == 0.0
    assert offers["OF001"]["tariff_rate"] == 0.2
    assert offers["OF005"]["tariff_rate"] == 0.2

    planner = CandidatePlanner(repository)
    required = {key.split(":", 1)[1]: val for key, val in impact.shortfall.items()}
    offer_rows = list(offers.values())

    cost_plan = planner.propose("EVT001", impact.shortfall, impact.production_deadlines, "COST", "V1")
    delivery_plan = planner.propose("EVT001", impact.shortfall, impact.production_deadlines, "DELIVERY", "V2")
    diversity_plan = planner.propose("EVT001", impact.shortfall, impact.production_deadlines, "SUPPLIER_DIVERSITY", "V3")

    for plan in (cost_plan, delivery_plan):
        baseline = pre_disruption_baseline_cost(plan.allocations, offer_rows)
        val = planner.validate("EVT001", plan, required, 600000.0, baseline)
        assert plan.candidate_cost_inr == 4373000.0
        assert baseline == 3840000.0
        assert val.calculations["extra_cost_inr"] == 533000.0
        assert val.valid

    div_baseline = pre_disruption_baseline_cost(diversity_plan.allocations, offer_rows)
    div_val = planner.validate("EVT001", diversity_plan, required, 600000.0, div_baseline)
    assert diversity_plan.candidate_cost_inr == 4530000.0
    assert div_baseline == 3840000.0
    assert div_val.calculations["extra_cost_inr"] == 690000.0
    assert not div_val.valid


def test_supabase_candidate_offers_gates_tariff_by_import_date():
    """SupabaseOperationsRepository.candidate_offers must zero out pre-effective tariff rates."""

    tables = {
        "suppliers": [{"supplier_id": "S01", "country_code": "CN", "active": 1}],
        "components": [{"component_id": "C01", "hs_code": "8542"}],
        "qualifications": [
            {
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "status": "APPROVED",
                "valid_from": "2026-01-01",
                "valid_until": "2026-12-31",
            }
        ],
        "supplier_capacity": [
            {
                "supplier_id": "S01",
                "window_start": "2026-11-02",
                "window_end": "2026-11-30",
                "spare_pieces": 20000,
            }
        ],
        "fx_rates": [{"from_currency": "INR", "to_currency": "INR", "rate": 1.0}],
        "disruptions": [{"event_id": "EVT001", "policy_id": "POL-NEW"}],
        "tariff_policies": [
            {
                "policy_id": "POL-NEW",
                "hs_code": "8542",
                "origin_country": "CN",
                "rate": 0.2,
                "effective_from": "2026-11-15",
                "effective_until": "",
            }
        ],
        "supplier_offers": [
            {
                "offer_id": "OF001",
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "mode": "REGULAR",
                "currency": "INR",
                "price_per_quote_unit": 500.0,
                "expected_arrival_date": "2026-11-18",
                "import_date": "2026-11-17",
            },
            {
                "offer_id": "OF002",
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "mode": "EXPEDITE",
                "currency": "INR",
                "price_per_quote_unit": 500.0,
                "expected_arrival_date": "2026-11-12",
                "import_date": "2026-11-11",
            },
        ],
    }

    class _FakeRepo:
        def select(self, table: str, columns: str = "*"):
            return tables.get(table, [])

    ops = SupabaseOperationsRepository(_FakeRepo())
    rows = {row["offer_id"]: row for row in ops.candidate_offers("EVT001", ["C01"])}
    assert rows["OF001"]["tariff_rate"] == 0.2
    assert rows["OF002"]["tariff_rate"] == 0.0


def test_sc03_duplicate_qualification_does_not_double_s01_capacity(tmp_path):
    """SC03: duplicate qualifications must not double S01 capacity from 1500 to 3000."""

    db_copy = tmp_path / "sc03.db"
    shutil.copy2("data/setuforge_operations.db", db_copy)
    conn = sqlite3.connect(db_copy)
    conn.execute("update supplier_capacity set spare_pieces = 1500 where capacity_id = 'CAP-S01'")
    conn.commit()
    conn.close()

    repository = SQLiteOperationsRepository(str(db_copy))
    offers = {row["offer_id"]: row for row in repository.candidate_offers("EVT001", ["C01"])}
    assert offers["OF001"]["supplier_capacity_pieces"] == 1500
    assert offers["OF002"]["supplier_capacity_pieces"] == 1500
    assert offers["OF001"]["capacity_as_of"]

    impact = ImpactCalculator(repository).calculate("EVT001")
    planner = CandidatePlanner(repository)
    proposal = planner.propose("EVT001", impact.shortfall, impact.production_deadlines)
    s01_allocated = sum(int(a["quantity_pieces"]) for a in proposal.allocations if a["supplier_id"] == "S01")
    assert s01_allocated <= 1500

    sc03_request = PlanProposal(
        plan_id="PLAN-SC03-REQ",
        incident_id="EVT001",
        allocations=[
            {"offer_id": "OF001", "supplier_id": "S01", "component_id": "C01", "quantity_pieces": 1000},
            {"offer_id": "OF002", "supplier_id": "S01", "component_id": "C01", "quantity_pieces": 1000},
        ],
    )
    required = {key.split(":", 1)[1]: val for key, val in impact.shortfall.items()}
    validation = planner.validate("EVT001", sc03_request, required, 600000.0)
    assert not validation.valid
    assert any("S01: supplier-wide spare capacity exceeded" in err for err in validation.errors)


def test_supabase_candidate_offers_handles_multi_qualifications_and_latest_fx():
    """SupabaseOperationsRepository must accept any valid APPROVED qualification and latest FX date."""

    tables = {
        "suppliers": [{"supplier_id": "S01", "country_code": "CN", "active": 1}],
        "components": [{"component_id": "C01", "hs_code": "8542"}],
        "qualifications": [
            {
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "status": "EXPIRED",
                "valid_from": "2025-01-01",
                "valid_until": "2025-12-31",
            },
            {
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "status": "APPROVED",
                "valid_from": "2026-01-01",
                "valid_until": "2026-12-31",
            },
        ],
        "supplier_capacity": [
            {
                "supplier_id": "S01",
                "window_start": "2026-11-02",
                "window_end": "2026-11-30",
                "spare_pieces": 1500,
                "as_of": "2026-11-02T08:00:00+05:30",
            }
        ],
        "fx_rates": [
            {"from_currency": "USD", "to_currency": "INR", "rate": 80.0, "valid_on": "2026-10-01"},
            {"from_currency": "USD", "to_currency": "INR", "rate": 84.5, "valid_on": "2026-11-02"},
        ],
        "disruptions": [{"event_id": "EVT001", "policy_id": "POL-NEW"}],
        "tariff_policies": [],
        "supplier_offers": [
            {
                "offer_id": "OF001",
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "mode": "REGULAR",
                "currency": "USD",
                "price_per_quote_unit": 10.0,
                "expected_arrival_date": "2026-11-18",
            }
        ],
    }

    class _FakeRepo:
        def select(self, table: str, columns: str = "*"):
            return tables.get(table, [])

    ops = SupabaseOperationsRepository(_FakeRepo())
    row = ops.candidate_offers("EVT001", ["C01"])[0]
    assert row["qualification_valid"] is True
    assert row["fx_rate"] == 84.5
    assert row["capacity_as_of"] == "2026-11-02T08:00:00+05:30"


def test_sc09_stale_capacity_excluded_and_blocked_in_validate(tmp_path):
    """SC09: stale S02 capacity (>7 days) is skipped in propose() and blocked in validate()."""

    db_copy = tmp_path / "sc09.db"
    shutil.copy2("data/setuforge_operations.db", db_copy)
    conn = sqlite3.connect(db_copy)
    conn.execute("update supplier_capacity set as_of = '2026-10-15T09:00:00+05:30' where capacity_id = 'CAP-S02'")
    conn.commit()
    conn.close()

    repository = SQLiteOperationsRepository(str(db_copy))
    impact = ImpactCalculator(repository).calculate("EVT001")
    deadlines = impact.component_deadlines or impact.production_deadlines
    planner = CandidatePlanner(repository, snapshot_date="2026-11-02")

    proposal = planner.propose("EVT001", impact.shortfall, deadlines)
    assert all(a["offer_id"] != "OF003" for a in proposal.allocations)
    assert any("OF003" in note and "2026-10-15" in note and "stale" in note for note in proposal.assumptions)

    manual_stale = PlanProposal(
        plan_id="PLAN-SC09-MANUAL",
        incident_id="EVT001",
        allocations=[{"offer_id": "OF003", "supplier_id": "S02", "component_id": "C01", "quantity_pieces": 1000}],
    )
    required = {key.split(":", 1)[1]: val for key, val in impact.shortfall.items()}
    validation = planner.validate("EVT001", manual_stale, required, 600000.0, deadlines=deadlines)
    assert not validation.valid
    assert any("stale" in err and "reconfirmation" in err for err in validation.errors)


def test_validate_rejects_late_arrival_when_deadlines_provided():
    """CandidatePlanner.validate() must reject offers arriving after the production deadline."""

    repository = SQLiteOperationsRepository("data/setuforge_operations.db")
    planner = CandidatePlanner(repository, snapshot_date="2026-11-02")
    late_plan = PlanProposal(
        plan_id="PLAN-LATE",
        incident_id="EVT001",
        allocations=[{"offer_id": "OF001", "supplier_id": "S01", "component_id": "C01", "quantity_pieces": 1000}],
    )
    validation = planner.validate(
        "EVT001",
        late_plan,
        {"C01": 1000},
        600000.0,
        deadlines={"PL01:C01": "2026-11-10"},
    )
    assert not validation.valid
    assert any("arrival misses production deadline" in err for err in validation.errors)


def test_sc11_stale_or_missing_eur_fx_blocks_validation():
    """SC11: non-INR offer with only a stale FX row must resolve fx_rate=None and fail validation."""

    tables = {
        "suppliers": [{"supplier_id": "S02", "country_code": "VN", "active": 1}],
        "components": [{"component_id": "C01", "hs_code": "8542"}],
        "qualifications": [
            {
                "supplier_id": "S02",
                "component_id": "C01",
                "plant_id": "PL01",
                "status": "APPROVED",
                "valid_from": "2026-01-01",
                "valid_until": "2026-12-31",
            }
        ],
        "supplier_capacity": [
            {
                "supplier_id": "S02",
                "window_start": "2026-11-02",
                "window_end": "2026-11-30",
                "spare_pieces": 2500,
                "as_of": "2026-11-02T08:00:00+05:30",
            }
        ],
        "fx_rates": [
            {"from_currency": "EUR", "to_currency": "INR", "rate": 90.0, "valid_on": "2026-10-01"},
        ],
        "disruptions": [{"event_id": "EVT001", "policy_id": "POL-NEW"}],
        "tariff_policies": [],
        "supplier_offers": [
            {
                "offer_id": "OF003",
                "supplier_id": "S02",
                "component_id": "C01",
                "plant_id": "PL01",
                "mode": "REGULAR",
                "currency": "EUR",
                "price_per_quote_unit": 7.0,
                "pieces_per_quote_unit": 1,
                "freight_per_piece_inr": 20.0,
                "moq_pieces": 100,
                "order_multiple_pieces": 100,
                "offer_cap_pieces": 2500,
                "valid_until": "2026-11-30",
                "expected_arrival_date": "2026-11-16",
            }
        ],
    }

    class _FakeRepo:
        def select(self, table: str, columns: str = "*"):
            return tables.get(table, [])

    ops = SupabaseOperationsRepository(_FakeRepo())
    row = ops.candidate_offers("EVT001", ["C01"], "2026-11-02")[0]
    assert row["fx_rate"] is None

    planner = CandidatePlanner(ops, snapshot_date="2026-11-02")
    plan = PlanProposal(
        plan_id="PLAN-SC11",
        incident_id="EVT001",
        allocations=[{"offer_id": "OF003", "supplier_id": "S02", "component_id": "C01", "quantity_pieces": 500}],
    )
    validation = planner.validate("EVT001", plan, {"C01": 500}, 600000.0)
    assert not validation.valid
    assert any("FX" in err for err in validation.errors)


def test_moq_justified_overbuy_discloses_excess_and_prices_all_units():
    """When remainder is below MOQ, planner rounds up within cap and fully prices excess units."""

    tables = {
        "suppliers": [{"supplier_id": "S01", "country_code": "IN", "active": 1}],
        "components": [{"component_id": "C01", "hs_code": "8542"}],
        "qualifications": [
            {
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "status": "APPROVED",
                "valid_from": "2026-01-01",
                "valid_until": "2026-12-31",
            }
        ],
        "supplier_capacity": [
            {
                "supplier_id": "S01",
                "window_start": "2026-11-01",
                "window_end": "2026-11-30",
                "spare_pieces": 2000,
                "as_of": "2026-11-02T08:00:00+05:30",
            }
        ],
        "fx_rates": [{"from_currency": "INR", "to_currency": "INR", "rate": 1.0, "valid_on": "2026-11-02"}],
        "disruptions": [{"event_id": "EVT001", "policy_id": "POL-NEW"}],
        "tariff_policies": [],
        "supplier_offers": [
            {
                "offer_id": "OF001",
                "supplier_id": "S01",
                "component_id": "C01",
                "plant_id": "PL01",
                "mode": "REGULAR",
                "currency": "INR",
                "price_per_quote_unit": 100.0,
                "pieces_per_quote_unit": 1,
                "freight_per_piece_inr": 0.0,
                "moq_pieces": 1000,
                "order_multiple_pieces": 500,
                "offer_cap_pieces": 1800,
                "valid_until": "2026-11-30",
                "expected_arrival_date": "2026-11-10",
            }
        ],
    }

    class _FakeRepo:
        def select(self, table: str, columns: str = "*"):
            return tables.get(table, [])

    ops = SupabaseOperationsRepository(_FakeRepo())
    planner = CandidatePlanner(ops, snapshot_date="2026-11-02")
    proposal = planner.propose("EVT001", {"PL01:C01": 300}, {"PL01:C01": "2026-11-20"})
    assert len(proposal.allocations) == 1
    assert proposal.allocations[0]["quantity_pieces"] == 1000
    assert proposal.candidate_cost_inr == 100000.0
    assert any("+700 excess pcs" in note for note in proposal.assumptions)

    validation = planner.validate("EVT001", proposal, {"C01": 300}, 600000.0, pre_event_cost_inr=30000.0)
    assert validation.valid
    assert validation.calculations["excess_pieces_C01"] == 700.0
    assert any("justified overbuy of 700 excess pieces" in w for w in validation.warnings)
