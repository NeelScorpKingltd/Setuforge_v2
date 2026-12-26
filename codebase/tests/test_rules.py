"""Unit tests for deterministic costing and validation rules."""

from setuforge_app.models import Allocation, Offer
from setuforge_app.rules import (
    effective_tariff_rate,
    landed_cost_per_piece,
    pre_disruption_baseline_cost,
    validate_plan,
)


def make_offer(**changes):
    values = dict(
        offer_id="OF1", supplier_id="S1", component_id="C1",
        price_per_quote_unit=100, pieces_per_quote_unit=1,
        freight_per_piece_inr=10, currency="INR", moq_pieces=100,
        order_multiple_pieces=100, offer_cap_pieces=1000,
        supplier_capacity_pieces=1000,
    )
    values.update(changes)
    return Offer(**values)


def test_landed_cost_applies_tariff():
    offer = make_offer(tariff_rate=0.2)
    assert landed_cost_per_piece(offer, None) == 130


def test_validator_rejects_shared_supplier_capacity():
    first = make_offer(offer_id="OF1", component_id="C1", supplier_capacity_pieces=1500)
    second = make_offer(offer_id="OF2", component_id="C2", supplier_capacity_pieces=1500)
    result = validate_plan(
        [Allocation("OF1", "S1", "C1", 1000), Allocation("OF2", "S1", "C2", 1000)],
        {"OF1": first, "OF2": second},
        {"C1": 1000, "C2": 1000},
        pre_event_cost_inr=0,
        authority_limit_inr=1000000,
    )
    assert not result.valid
    assert any("capacity" in error for error in result.errors)


def test_validator_blocks_missing_fx():
    offer = make_offer(currency="EUR")
    result = validate_plan(
        [Allocation("OF1", "S1", "C1", 100)], {"OF1": offer}, {"C1": 100}, 0, 1000000
    )
    assert not result.valid
    assert any("FX" in error for error in result.errors)


def test_validator_uses_incremental_cost_for_authority():
    """A plan within extra-cost authority remains valid even when its total cost is larger."""

    offer = make_offer(tariff_rate=0.2)
    result = validate_plan(
        [Allocation("OF1", "S1", "C1", 100)],
        {"OF1": offer},
        {"C1": 100},
        pre_event_cost_inr=11000,
        authority_limit_inr=2500,
    )
    assert result.valid
    assert result.calculations["candidate_cost_inr"] == 13000
    assert result.calculations["extra_cost_inr"] == 2000


def test_effective_tariff_rate_gates_by_import_date():
    policy = {"rate": 0.2, "effective_from": "2026-11-15", "effective_until": "2026-11-30"}
    assert effective_tariff_rate("2026-11-11", policy) == 0.0
    assert effective_tariff_rate("2026-11-14", policy) == 0.0
    assert effective_tariff_rate("2026-11-15", policy) == 0.2
    assert effective_tariff_rate("2026-11-30", policy) == 0.2
    assert effective_tariff_rate("2026-12-01", policy) == 0.0
    assert effective_tariff_rate("", policy) == 0.0
    open_ended = {"rate": 0.2, "effective_from": "2026-11-15", "effective_until": ""}
    assert effective_tariff_rate("2026-12-10", open_ended) == 0.2


def test_pre_disruption_baseline_uses_cheapest_regular_offer():
    """Switching from a cheaper REGULAR offer to a tariff-free alternative must show positive extra cost."""

    offer_rows = [
        {
            "offer_id": "OF001",
            "plant_id": "PL01",
            "component_id": "C01",
            "mode": "REGULAR",
            "currency": "INR",
            "fx_rate": 1.0,
            "price_per_quote_unit": 500.0,
            "pieces_per_quote_unit": 1,
            "freight_per_piece_inr": 30.0,
        },
        {
            "offer_id": "OF002",
            "plant_id": "PL01",
            "component_id": "C01",
            "mode": "EXPEDITE",
            "currency": "INR",
            "fx_rate": 1.0,
            "price_per_quote_unit": 500.0,
            "pieces_per_quote_unit": 1,
            "freight_per_piece_inr": 100.0,
        },
        {
            "offer_id": "OF003",
            "plant_id": "PL01",
            "component_id": "C01",
            "mode": "REGULAR",
            "currency": "INR",
            "fx_rate": 1.0,
            "price_per_quote_unit": 550.0,
            "pieces_per_quote_unit": 1,
            "freight_per_piece_inr": 40.0,
        },
    ]
    allocations = [
        {"offer_id": "OF003", "component_id": "C01", "quantity_pieces": 1000},
        {"offer_id": "OF002", "component_id": "C01", "quantity_pieces": 500},
    ]
    baseline = pre_disruption_baseline_cost(allocations, offer_rows)
    assert baseline == 1500 * 530.0
    candidate_cost = 1000 * 590.0 + 500 * 600.0
    assert candidate_cost - baseline == 95000.0


def test_validator_discloses_justified_overbuy_excess_units():
    offer = make_offer(moq_pieces=1000, order_multiple_pieces=500, offer_cap_pieces=1800)
    result = validate_plan(
        [Allocation("OF1", "S1", "C1", 1000)],
        {"OF1": offer},
        {"C1": 300},
        pre_event_cost_inr=0,
        authority_limit_inr=1000000,
    )
    assert result.valid
    assert result.calculations["excess_pieces_C1"] == 700.0
    assert any("justified overbuy of 700 excess pieces" in w for w in result.warnings)
