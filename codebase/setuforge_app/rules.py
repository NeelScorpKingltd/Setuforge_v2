"""Deterministic supply-chain calculations and independent plan validation.

This module intentionally has no LLM dependency. It is the enforcement boundary
for quantities, units, costs, authority and supplier capacity.
"""

from collections import defaultdict

from .models import Allocation, Offer, RuleValidationResult


def normalized_price_inr(offer: Offer, fx_rate: float | None) -> float:
    """Return price per physical piece in INR, or fail on missing currency data."""

    if offer.pieces_per_quote_unit <= 0:
        raise ValueError("pieces_per_quote_unit must be positive")
    if offer.currency != "INR" and fx_rate is None:
        raise ValueError(f"missing FX rate for {offer.currency} to INR")
    return offer.price_per_quote_unit / offer.pieces_per_quote_unit * (fx_rate or 1.0)


def landed_cost_per_piece(offer: Offer, fx_rate: float | None) -> float:
    """Calculate normalized price plus freight and applicable exercise tariff."""

    base = normalized_price_inr(offer, fx_rate)
    return base + offer.freight_per_piece_inr + (base * offer.tariff_rate)


def validate_plan(
    allocations: list[Allocation],
    offers: dict[str, Offer],
    required_by_component: dict[str, int],
    pre_event_cost_inr: float,
    authority_limit_inr: float,
    fx_rates: dict[str, float] | None = None,
) -> RuleValidationResult:
    """Independently validate a proposed allocation against the rule contract."""

    result = RuleValidationResult(valid=True)
    fx_rates = fx_rates or {}
    allocated_by_component: dict[str, int] = defaultdict(int)
    allocated_by_supplier: dict[str, int] = defaultdict(int)
    total_cost = 0.0

    for allocation in allocations:
        offer = offers.get(allocation.offer_id)
        if offer is None:
            result.errors.append(f"unknown offer: {allocation.offer_id}")
            continue
        qty = allocation.quantity_pieces
        allocated_by_component[allocation.component_id] += qty
        allocated_by_supplier[allocation.supplier_id] += qty
        if qty <= 0:
            result.errors.append(f"{allocation.offer_id}: quantity must be positive")
        if qty > offer.offer_cap_pieces:
            result.errors.append(f"{allocation.offer_id}: offer cap exceeded")
        if qty > 0 and qty < offer.moq_pieces:
            result.errors.append(f"{allocation.offer_id}: MOQ not met")
        if qty > 0 and qty % offer.order_multiple_pieces:
            result.errors.append(f"{allocation.offer_id}: order multiple violated")
        if not offer.supplier_active:
            result.errors.append(f"{allocation.offer_id}: supplier inactive")
        if not offer.qualification_valid:
            result.errors.append(f"{allocation.offer_id}: qualification invalid at arrival")
        if not offer.arrives_before_deadline:
            result.errors.append(f"{allocation.offer_id}: arrival misses production deadline")
        if not offer.quote_current:
            result.errors.append(f"{allocation.offer_id}: quote is stale or expired")
        if not offer.capacity_current:
            result.warnings.append(f"{allocation.offer_id}: capacity requires reconfirmation")
        try:
            unit_cost = landed_cost_per_piece(offer, fx_rates.get(offer.currency))
            total_cost += unit_cost * qty
        except ValueError as exc:
            result.errors.append(f"{allocation.offer_id}: {exc}")

    for component_id, required in required_by_component.items():
        if allocated_by_component[component_id] < required:
            result.errors.append(
                f"{component_id}: uncovered demand {required - allocated_by_component[component_id]} pieces"
            )

    for supplier_id, quantity in allocated_by_supplier.items():
        supplier_caps = [o.supplier_capacity_pieces for o in offers.values() if o.supplier_id == supplier_id]
        if supplier_caps and quantity > max(supplier_caps):
            result.errors.append(f"{supplier_id}: supplier-wide spare capacity exceeded")

    extra_cost = total_cost - pre_event_cost_inr
    result.calculations = {
        "candidate_cost_inr": round(total_cost, 2),
        "extra_cost_inr": round(extra_cost, 2),
        "authority_limit_inr": authority_limit_inr,
    }
    if extra_cost > authority_limit_inr:
        result.errors.append("candidate exceeds approver extra-cost authority")
    result.valid = not result.errors
    return result

