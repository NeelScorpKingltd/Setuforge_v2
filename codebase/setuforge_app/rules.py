"""Deterministic supply-chain calculations and independent plan validation.

This module intentionally has no LLM dependency. It is the enforcement boundary
for quantities, units, costs, authority and supplier capacity.
"""

from collections import defaultdict
from datetime import date
from typing import Any

from .models import Allocation, Offer, RuleValidationResult


def is_capacity_current(
    capacity_as_of: str | None, snapshot_date: str, max_age_days: int = 7
) -> bool:
    """Return True when capacity evidence is absent or within ``max_age_days`` of snapshot."""

    if not capacity_as_of or not snapshot_date:
        return True
    try:
        as_of_d = date.fromisoformat(str(capacity_as_of).strip()[:10])
        snap_d = date.fromisoformat(str(snapshot_date).strip()[:10])
    except ValueError:
        return False
    return (snap_d - as_of_d).days <= max_age_days


def resolve_fx_rate(
    currency: str | None, fx_rows: list[dict[str, Any]], snapshot_date: str
) -> float | None:
    """Resolve INR=1.0 or an exact ``valid_on == snapshot_date`` FX rate to INR."""

    curr = str(currency or "INR").strip().upper()
    if curr == "INR":
        return 1.0
    target_date = str(snapshot_date or "").strip()[:10]
    for row in fx_rows:
        if (
            str(row.get("from_currency") or "").strip().upper() == curr
            and str(row.get("to_currency") or "").strip().upper() == "INR"
            and str(row.get("valid_on") or "").strip()[:10] == target_date
            and row.get("rate") is not None
        ):
            return float(row["rate"])
    return None


def effective_tariff_rate(import_date: str | None, policy: dict[str, Any] | None) -> float:
    """Return a policy's tariff rate only when ``import_date`` falls in its effective window."""

    if not policy:
        return 0.0
    rate = float(policy.get("rate") or 0.0)
    if rate <= 0.0:
        return 0.0
    dt = str(import_date or "").strip()[:10]
    eff_from = str(policy.get("effective_from") or "").strip()[:10]
    eff_until = str(policy.get("effective_until") or "").strip()[:10]
    if eff_from and (not dt or dt < eff_from):
        return 0.0
    if eff_until and (not dt or dt > eff_until):
        return 0.0
    return rate


def pre_disruption_baseline_cost(
    allocations: list[dict[str, Any]],
    offer_rows: list[dict[str, Any]],
) -> float:
    """Compute zero-tariff baseline procurement cost for the allocated quantities.

    For each ``(plant_id, component_id)`` (falling back to ``component_id``),
    select the lowest zero-tariff landed unit cost among ``REGULAR`` offers
    (or all offers for that key if no ``REGULAR`` offer exists).
    """

    by_offer: dict[str, tuple[dict[str, Any], float]] = {}
    by_plant_comp: dict[tuple[str, str], list[tuple[str, float]]] = defaultdict(list)
    by_comp: dict[str, list[tuple[str, float]]] = defaultdict(list)

    for row in offer_rows:
        currency = str(row.get("currency") or "INR")
        raw_fx = row.get("fx_rate")
        if currency != "INR" and raw_fx is None:
            continue
        fx = float(raw_fx) if raw_fx is not None else 1.0
        pieces = max(int(row.get("pieces_per_quote_unit") or 1), 1)
        base = float(row.get("price_per_quote_unit") or 0.0) / pieces * fx
        unit_no_tariff = base + float(row.get("freight_per_piece_inr") or 0.0)
        mode = str(row.get("mode") or "REGULAR").upper()
        oid = str(row.get("offer_id") or "")
        pid = str(row.get("plant_id") or "")
        cid = str(row.get("component_id") or "")
        if oid:
            by_offer[oid] = (row, unit_no_tariff)
        if pid and cid:
            by_plant_comp[(pid, cid)].append((mode, unit_no_tariff))
        if cid:
            by_comp[cid].append((mode, unit_no_tariff))

    def _pick_unit_cost(entries: list[tuple[str, float]]) -> float:
        regular = [cost for mode, cost in entries if mode == "REGULAR"]
        pool = regular if regular else [cost for _mode, cost in entries]
        return min(pool)

    total = 0.0
    for alloc in allocations:
        qty = int(alloc.get("quantity_pieces") or 0)
        if qty <= 0:
            continue
        oid = str(alloc.get("offer_id") or "")
        cid = str(alloc.get("component_id") or "")
        pid = str(alloc.get("plant_id") or "")
        if not pid and oid in by_offer:
            pid = str(by_offer[oid][0].get("plant_id") or "")
        if (pid, cid) in by_plant_comp:
            unit_cost = _pick_unit_cost(by_plant_comp[(pid, cid)])
        elif cid in by_comp:
            unit_cost = _pick_unit_cost(by_comp[cid])
        elif oid in by_offer:
            unit_cost = by_offer[oid][1]
        else:
            unit_cost = 0.0
        total += unit_cost * qty
    return round(total, 2)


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
            result.errors.append(
                f"{allocation.offer_id}: capacity evidence is stale (>7 days); reconfirmation required"
            )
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
        elif allocated_by_component[component_id] > required:
            excess = allocated_by_component[component_id] - required
            result.calculations[f"excess_pieces_{component_id}"] = float(excess)
            result.warnings.append(
                f"{component_id}: justified overbuy of {excess} excess pieces (fully included in candidate_cost_inr)"
            )

    for supplier_id, quantity in allocated_by_supplier.items():
        supplier_caps = [o.supplier_capacity_pieces for o in offers.values() if o.supplier_id == supplier_id]
        if supplier_caps and quantity > max(supplier_caps):
            result.errors.append(f"{supplier_id}: supplier-wide spare capacity exceeded")

    extra_cost = total_cost - pre_event_cost_inr
    result.calculations.update({
        "candidate_cost_inr": round(total_cost, 2),
        "extra_cost_inr": round(extra_cost, 2),
        "authority_limit_inr": authority_limit_inr,
    })
    if extra_cost > authority_limit_inr:
        result.errors.append("candidate exceeds approver extra-cost authority")
    result.valid = not result.errors
    return result

