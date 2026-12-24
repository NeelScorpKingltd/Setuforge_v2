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

    def propose(self, event_id: str, shortfall: dict[str, int], deadlines: dict[str, str], strategy: str = "COST", plan_suffix: str = "V1") -> PlanProposal:
        """Allocate shortfall using a transparent cost, delivery, or supplier strategy."""

        component_ids = sorted({key.split(":", 1)[1] for key in shortfall})
        rows = self.repository.candidate_offers(event_id, component_ids)
        earliest_deadline = min(deadlines.values()) if deadlines else "9999-12-31"
        offers: list[tuple[Offer, float, str, str]] = []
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
                offers.append((offer, landed_cost_per_piece(offer, float(fx_rate)), row["plant_id"], row["expected_arrival_date"]))

        if strategy == "DELIVERY":
            offers.sort(key=lambda item: (item[3], item[1], item[0].supplier_id))
        elif strategy == "SUPPLIER_DIVERSITY":
            offers.sort(key=lambda item: (item[0].supplier_id, item[1], item[3]))
        else:
            offers.sort(key=lambda item: (item[1], item[3], item[0].supplier_id))

        allocations: list[Allocation] = []
        total_cost = 0.0
        allocation_keys = list(shortfall.items())
        if strategy == "CUSTOMER_PRIORITY":
            # The caller supplies only the Critical/High target for this plan.
            # Sort deterministically so earlier deadlines are protected first.
            allocation_keys.sort(key=lambda item: item[0])
        for key, required in allocation_keys:
            plant_id, component_id = key.split(":", 1)
            remaining = int(required)
            candidates = [(o, c) for o, c, plant, _arrival in offers if o.component_id == component_id and plant == plant_id]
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
            plan_id=f"PLAN-{event_id}-{plan_suffix}", incident_id=event_id,
            allocations=[a.__dict__ for a in allocations],
            assumptions=[
                ("Prioritizes Critical and High customer demand" if strategy == "CUSTOMER_PRIORITY" else f"Greedy {strategy.lower()}-ranked draft"),
                "No resources reserved until approval",
            ],
            candidate_cost_inr=round(total_cost, 2),
        )

    def validate(
        self,
        event_id: str,
        proposal: PlanProposal,
        required: dict[str, int],
        authority_limit: float,
        pre_event_cost_inr: float | None = None,
    ) -> RuleValidationResult:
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
        # Proposal rows may contain UI enrichment fields (plant, delivery and
        # calculated costs). Keep only the allocation contract for validation.
        allocations = [
            Allocation(
                offer_id=a["offer_id"],
                supplier_id=a["supplier_id"],
                component_id=a["component_id"],
                quantity_pieces=int(a["quantity_pieces"]),
                expected_arrival_date=a.get("expected_arrival_date", ""),
                unit_cost_inr=float(a.get("unit_cost_inr", 0)),
                estimated_cost_inr=float(a.get("estimated_cost_inr", 0)),
            )
            for a in proposal.allocations
        ]
        baseline = proposal.pre_event_cost_inr if pre_event_cost_inr is None else pre_event_cost_inr
        return validate_plan(allocations, offers, required, baseline, authority_limit, fx_rates)
