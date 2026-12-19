"""Small deterministic candidate-plan generator."""

from datetime import date
from math import ceil

from .models import Allocation, Offer, PlanProposal, RuleValidationResult
from .repositories import SQLiteOperationsRepository
from .rules import landed_cost_per_piece, validate_plan


class CandidatePlanner:
    """Build a lowest-cost draft without reserving inventory or contacting suppliers."""

    def __init__(self, repository: SQLiteOperationsRepository, snapshot_date: str = "2026-11-02") -> None:
        self.repository = repository
        self.snapshot_date = snapshot_date

    def propose(self, event_id: str, shortfall: dict[str, int], deadlines: dict[str, str]) -> PlanProposal:
        """Allocate each plant/component shortfall across eligible offers."""

        component_ids = sorted({key.split(":", 1)[1] for key in shortfall})
        rows = self.repository.candidate_offers(event_id, component_ids)
        earliest_deadline = min(deadlines.values()) if deadlines else "9999-12-31"
        offers: list[tuple[Offer, float, str]] = []
        for row in rows:
            if row["expected_arrival_date"] > earliest_deadline:
                continue
            fx_rate = row.get("fx_rate")
            if fx_rate is None:
                continue
            offer = Offer(
                offer_id=row["offer_id"], supplier_id=row["supplier_id"], component_id=row["component_id"],
                price_per_quote_unit=float(row["price_per_quote_unit"]),
                pieces_per_quote_unit=int(row["pieces_per_quote_unit"]),
                freight_per_piece_inr=float(row["freight_per_piece_inr"]), currency=row["currency"],
                moq_pieces=int(row["moq_pieces"]), order_multiple_pieces=int(row["order_multiple_pieces"]),
                offer_cap_pieces=int(row["offer_cap_pieces"]), supplier_capacity_pieces=int(row["supplier_capacity_pieces"]),
                supplier_active=bool(row["supplier_active"]), qualification_valid=bool(row["qualification_valid"]),
                quote_current=row["valid_until"] >= self.snapshot_date, tariff_rate=float(row["tariff_rate"] or 0),
            )
            if offer.supplier_active and offer.qualification_valid and offer.quote_current:
                offers.append((offer, landed_cost_per_piece(offer, float(fx_rate)), row["plant_id"]))

        allocations: list[Allocation] = []
        total_cost = 0.0
        for key, required in shortfall.items():
            plant_id, component_id = key.split(":", 1)
            remaining = int(required)
            candidates = [(o, c) for o, c, plant in offers if o.component_id == component_id and plant == plant_id]
            for offer, cost in candidates:
                if remaining <= 0:
                    break
                capacity = min(offer.offer_cap_pieces, offer.supplier_capacity_pieces)
                quantity = min(remaining, capacity)
                if quantity < offer.moq_pieces:
                    continue
                quantity = (quantity // offer.order_multiple_pieces) * offer.order_multiple_pieces
                if quantity < offer.moq_pieces:
                    continue
                allocations.append(Allocation(offer.offer_id, offer.supplier_id, component_id, quantity))
                total_cost += quantity * cost
                remaining -= quantity

        return PlanProposal(
            plan_id=f"PLAN-{event_id}-V1", incident_id=event_id,
            allocations=[a.__dict__ for a in allocations],
            assumptions=["Greedy lowest-landed-cost draft", "No resources reserved until approval"],
            candidate_cost_inr=round(total_cost, 2),
        )

    def validate(self, event_id: str, proposal: PlanProposal, required: dict[str, int], authority_limit: float) -> RuleValidationResult:
        """Rebuild offer facts and independently validate a draft proposal."""

        component_ids = sorted({a["component_id"] for a in proposal.allocations})
        rows = self.repository.candidate_offers(event_id, component_ids)
        offers: dict[str, Offer] = {}
        fx_rates: dict[str, float] = {}
        for row in rows:
            offers[row["offer_id"]] = Offer(
                offer_id=row["offer_id"], supplier_id=row["supplier_id"], component_id=row["component_id"],
                price_per_quote_unit=float(row["price_per_quote_unit"]), pieces_per_quote_unit=int(row["pieces_per_quote_unit"]),
                freight_per_piece_inr=float(row["freight_per_piece_inr"]), currency=row["currency"], moq_pieces=int(row["moq_pieces"]),
                order_multiple_pieces=int(row["order_multiple_pieces"]), offer_cap_pieces=int(row["offer_cap_pieces"]),
                supplier_capacity_pieces=int(row["supplier_capacity_pieces"]), supplier_active=bool(row["supplier_active"]),
                qualification_valid=bool(row["qualification_valid"]), quote_current=row["valid_until"] >= self.snapshot_date,
                tariff_rate=float(row["tariff_rate"] or 0),
            )
            if row.get("fx_rate") is not None:
                fx_rates[row["currency"]] = float(row["fx_rate"])
        allocations = [Allocation(**a) for a in proposal.allocations]
        return validate_plan(allocations, offers, required, 0.0, authority_limit, fx_rates)
