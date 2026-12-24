"""Unit tests for deterministic costing and validation rules."""

from setuforge_app.models import Allocation, Offer
from setuforge_app.rules import landed_cost_per_piece, validate_plan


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
