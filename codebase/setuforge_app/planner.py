"""Small deterministic candidate-plan generator."""

from math import ceil

from .models import Allocation, Offer, PlanProposal, RuleValidationResult
from .repositories import SQLiteOperationsRepository
from .rules import is_capacity_current, landed_cost_per_piece, validate_plan


class CandidatePlanner:
    """Build a lowest-cost draft without reserving inventory or contacting suppliers."""

    def __init__(self, repository: SQLiteOperationsRepository, snapshot_date: str = "2026-11-02") -> None:
        self.repository = repository
        self.snapshot_date = snapshot_date

    def _fetch_offers(self, event_id: str, component_ids: list[str]) -> list[dict]:
        """Pass snapshot_date when supported while staying compatible with 2-arg fakes."""

        try:
            return self.repository.candidate_offers(event_id, component_ids, self.snapshot_date)
        except TypeError:
            return self.repository.candidate_offers(event_id, component_ids)

    def propose(self, event_id: str, shortfall: dict[str, int], deadlines: dict[str, str], strategy: str = "COST", plan_suffix: str = "V1") -> PlanProposal:
        """Allocate shortfall using a transparent cost, delivery, or supplier strategy."""

        component_ids = sorted({key.split(":", 1)[1] for key in shortfall})
        rows = self._fetch_offers(event_id, component_ids)
        global_deadline = min(deadlines.values()) if deadlines else "9999-12-31"
        offers: list[tuple[Offer, float, str, str]] = []
        excluded_notes: list[str] = []
        for row in rows:
            pair_key = f"{row['plant_id']}:{row['component_id']}"
            target_deadline = (
                deadlines.get(pair_key)
                or deadlines.get(row["component_id"])
                or global_deadline
            )
            if row["expected_arrival_date"] > target_deadline:
                continue
            fx_rate = row.get("fx_rate")
            if fx_rate is None:
                continue
            cap_current = is_capacity_current(row.get("capacity_as_of"), self.snapshot_date)
            offer = Offer(
                offer_id=row["offer_id"], supplier_id=row["supplier_id"], component_id=row["component_id"],
                price_per_quote_unit=float(row["price_per_quote_unit"]),
                pieces_per_quote_unit=int(row["pieces_per_quote_unit"]),
                freight_per_piece_inr=float(row["freight_per_piece_inr"]), currency=row["currency"],
                moq_pieces=int(row["moq_pieces"]), order_multiple_pieces=int(row["order_multiple_pieces"]),
                offer_cap_pieces=int(row["offer_cap_pieces"]), supplier_capacity_pieces=int(row["supplier_capacity_pieces"]),
                supplier_active=bool(row["supplier_active"]), qualification_valid=bool(row["qualification_valid"]),
                quote_current=row["valid_until"] >= self.snapshot_date, capacity_current=cap_current,
                tariff_rate=float(row["tariff_rate"] or 0),
            )
            if not offer.capacity_current:
                as_of_label = str(row.get("capacity_as_of") or "")[:10]
                excluded_notes.append(
                    f"Excluded {offer.offer_id} ({offer.supplier_id}): stale capacity evidence as_of {as_of_label} (>7 days); reconfirmation required"
                )
                continue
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
        remaining_supplier_capacity: dict[str, int] = {}
        for offer, _cost, _plant, _arrival in offers:
            remaining_supplier_capacity[offer.supplier_id] = max(
                remaining_supplier_capacity.get(offer.supplier_id, 0),
                offer.supplier_capacity_pieces,
            )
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
                supplier_remaining = remaining_supplier_capacity.get(offer.supplier_id, offer.supplier_capacity_pieces)
                capacity = min(offer.offer_cap_pieces, supplier_remaining)
                quantity = min(remaining, capacity)
                if quantity < offer.moq_pieces:
                    continue
                quantity = (quantity // offer.order_multiple_pieces) * offer.order_multiple_pieces
                if quantity < offer.moq_pieces:
                    continue
                allocations.append(Allocation(offer.offer_id, offer.supplier_id, component_id, quantity))
                total_cost += quantity * cost
                remaining -= quantity
                remaining_supplier_capacity[offer.supplier_id] = max(supplier_remaining - quantity, 0)
            if remaining > 0:
                for offer, cost in candidates:
                    if remaining <= 0:
                        break
                    existing_idx = next(
                        (
                            idx
                            for idx, a in enumerate(allocations)
                            if a.offer_id == offer.offer_id and a.component_id == component_id
                        ),
                        None,
                    )
                    existing_qty = allocations[existing_idx].quantity_pieces if existing_idx is not None else 0
                    step = max(int(offer.order_multiple_pieces or 1), 1)
                    if existing_qty == 0:
                        new_total = max(offer.moq_pieces, ceil(remaining / step) * step)
                        delta = new_total
                    else:
                        delta = ceil(remaining / step) * step
                        new_total = existing_qty + delta
                    supplier_remaining = remaining_supplier_capacity.get(offer.supplier_id, offer.supplier_capacity_pieces)
                    if new_total > offer.offer_cap_pieces or delta > supplier_remaining:
                        continue
                    if existing_idx is not None:
                        allocations[existing_idx] = Allocation(
                            offer.offer_id, offer.supplier_id, component_id, new_total
                        )
                    else:
                        allocations.append(Allocation(offer.offer_id, offer.supplier_id, component_id, new_total))
                    excess = delta - remaining
                    total_cost += delta * cost
                    remaining_supplier_capacity[offer.supplier_id] = max(supplier_remaining - delta, 0)
                    excluded_notes.append(
                        f"Justified MOQ/multiple overbuy on {offer.offer_id} ({component_id}): ordered {new_total} pcs to cover {new_total - excess} pcs shortfall (+{excess} excess pcs fully priced at INR {round(excess * cost, 2)})"
                    )
                    remaining = 0
                    break

        return PlanProposal(
            plan_id=f"PLAN-{event_id}-{plan_suffix}", incident_id=event_id,
            strategy=strategy,
            allocations=[a.__dict__ for a in allocations],
            assumptions=[
                ("Prioritizes Critical and High customer demand" if strategy == "CUSTOMER_PRIORITY" else f"Greedy {strategy.lower()}-ranked draft"),
                "No resources reserved until approval",
                *excluded_notes,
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
        deadlines: dict[str, str] | None = None,
    ) -> RuleValidationResult:
        """Rebuild offer facts and independently validate a draft proposal."""

        component_ids = sorted({a["component_id"] for a in proposal.allocations})
        rows = self._fetch_offers(event_id, component_ids)
        global_deadline = min(deadlines.values()) if deadlines else "9999-12-31"
        offers: dict[str, Offer] = {}
        fx_rates: dict[str, float] = {}
        for row in rows:
            cap_current = is_capacity_current(row.get("capacity_as_of"), self.snapshot_date)
            if deadlines:
                pair_key = f"{row['plant_id']}:{row['component_id']}"
                target_deadline = (
                    deadlines.get(pair_key)
                    or deadlines.get(row["component_id"])
                    or global_deadline
                )
                arrives_on_time = str(row.get("expected_arrival_date") or "") <= target_deadline
            else:
                arrives_on_time = True
            offers[row["offer_id"]] = Offer(
                offer_id=row["offer_id"], supplier_id=row["supplier_id"], component_id=row["component_id"],
                price_per_quote_unit=float(row["price_per_quote_unit"]), pieces_per_quote_unit=int(row["pieces_per_quote_unit"]),
                freight_per_piece_inr=float(row["freight_per_piece_inr"]), currency=row["currency"], moq_pieces=int(row["moq_pieces"]),
                order_multiple_pieces=int(row["order_multiple_pieces"]), offer_cap_pieces=int(row["offer_cap_pieces"]),
                supplier_capacity_pieces=int(row["supplier_capacity_pieces"]), supplier_active=bool(row["supplier_active"]),
                qualification_valid=bool(row["qualification_valid"]), quote_current=row["valid_until"] >= self.snapshot_date,
                arrives_before_deadline=arrives_on_time, capacity_current=cap_current,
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
