"""Deterministic impact calculation over the supplied SQLite snapshot."""

from collections import defaultdict
from datetime import date, timedelta
from .models import EvidenceRefModel, ImpactResult
from .repositories import SQLiteOperationsRepository


class ImpactCalculator:
    """Calculate affected demand and shortfall without using an LLM."""

    def __init__(self, repository: SQLiteOperationsRepository) -> None:
        self.repository = repository

    @staticmethod
    def _deadline(due_date: str, production_days: int) -> str:
        """Subtract calendar production days from the customer due date."""

        return (date.fromisoformat(due_date) - timedelta(days=production_days)).isoformat()

    def calculate(self, event_id: str) -> ImpactResult:
        """Return demand, deadlines, supply and shortfall grouped by plant/component."""

        component_ids = self.repository.affected_components(event_id)
        requirements = self.repository.open_order_requirements(component_ids)
        inventory_rows = self.repository.inventory(component_ids)
        inbound_rows = self.repository.confirmed_inbound(component_ids)

        grouped_demand: dict[str, int] = defaultdict(int)
        grouped_inventory: dict[str, int] = defaultdict(int)
        grouped_inbound: dict[str, int] = defaultdict(int)
        grouped_shortfall: dict[str, int] = defaultdict(int)
        deadlines: dict[str, str] = {}
        affected_orders: set[str] = set()

        stock = {(row["plant_id"], row["component_id"]): row["available_pieces"] for row in inventory_rows}
        inbound = defaultdict(list)
        for row in inbound_rows:
            inbound[(row["plant_id"], row["component_id"])].append(row)
        inbound_used = defaultdict(int)

        # Process orders chronologically so earlier production deadlines consume
        # supply before later orders, matching the project rule contract.
        for row in requirements:
            order_id = row["order_id"]
            plant_id = row["plant_id"]
            component_id = row["component_id"]
            key = f"{plant_id}:{component_id}"
            deadline = self._deadline(row["due_date"], row["production_days"])
            deadlines[order_id] = deadline
            affected_orders.add(order_id)
            required = int(row["required_pieces"])
            grouped_demand[key] += required

            stock_key = (plant_id, component_id)
            usable_stock = min(stock.get(stock_key, 0), required)
            stock[stock_key] = stock.get(stock_key, 0) - usable_stock
            remaining = required - usable_stock

            for shipment in inbound[stock_key]:
                if remaining <= 0 or shipment["expected_arrival_date"] > deadline:
                    continue
                available = int(shipment["quantity_pieces"]) - inbound_used[shipment["inbound_id"]]
                used = min(available, remaining)
                inbound_used[shipment["inbound_id"]] += used
                grouped_inbound[key] += used
                remaining -= used

            grouped_shortfall[key] += max(0, remaining)

        for row in inventory_rows:
            grouped_inventory[f"{row['plant_id']}:{row['component_id']}"] += int(row["available_pieces"])

        evidence = [
            EvidenceRefModel(source_type="sql", source_id="v_open_component_demand", observed_at=""),
            EvidenceRefModel(source_type="sql", source_id="inventory", observed_at=""),
            EvidenceRefModel(source_type="sql", source_id="inbound_shipments", observed_at=""),
        ]
        return ImpactResult(
            incident_id=event_id,
            affected_orders=sorted(affected_orders),
            requirements=dict(grouped_demand),
            production_deadlines=deadlines,
            available_inventory=dict(grouped_inventory),
            timely_inbound=dict(grouped_inbound),
            shortfall=dict(grouped_shortfall),
            evidence_refs=evidence,
        )

