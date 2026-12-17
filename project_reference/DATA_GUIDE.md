# Data guide

## 1. Scope, clock and realism
Snapshot: **2 November 2026, 09:00 Asia/Kolkata**. Planning window: 2–30 November.
The fixture is an operational snapshot, not a stream from a live ERP. All identities,
prices, policies, communications and operating events are synthetic. The tariff is
an explicit exercise assumption, not a statement of law. Amounts are INR unless a
scenario changes an offer currency. Quantities are component pieces (`PC`).

The fixture has 24 tables / 3,190 rows, 2 convenience views, 27 documents and 20
scenario specifications. The main incident concerns one plant and two components;
the wider business and history make scoping and joins meaningful.

## 2. Read the business chain
A supplier offers a component to a plant. The plant assembles products using a bill
of materials (BOM). A customer order requires a quantity of a product by a due date.
A changed component cost or shortage therefore affects several orders downstream.
Inventory, inbound shipments, supplier capacity and qualifications constrain recovery.

| Group | Table | Rows | Meaning / principal join |
|---|---|---:|---|
| Reference | countries | 5 | Supplier origin and plant destination |
| Reference | plants | 3 | Production duration, calendar days |
| Reference | suppliers | 18 | Identity, origin, status and summary historical indicators |
| Reference | components | 30 | Component identity, HS classification and base unit |
| Product | products | 12 | Product, production plant and revenue assumption |
| Product | bom | 60 | Product -> component quantity per finished unit |
| Demand | customers | 24 | Customer identity and priority |
| Demand | sales_orders | 120 | 113 OPEN / 7 CANCELLED; plant and delivery due date |
| Demand | sales_order_lines | 120 | One product line per order in version 1 |
| Supply | inventory | 90 | Plant/component stock, reservation and quarantine |
| Supply | inbound_shipments | 30 | Confirmed, pending or cancelled future receipts |
| Supply | supplier_capacity | 18 | Supplier-wide spare pieces for the window |
| Supply | supplier_offers | 62 | Prices, quote units, freight, MOQ, modes and dates |
| Supply | qualifications | 62 | Component/plant approval evidence and validity |
| Policy | fx_rates | 1 | INR/INR identity; no EUR/INR rate is supplied |
| Policy | tariff_policies | 2 | Baseline zero rate; simulated replacement policy |
| Incident | disruptions | 1 | Announced tariff event EVT001 |
| Evidence | supplier_messages | 24 | Unstructured, potentially stale supplier statements |
| Evidence | documents | 27 | File index, provenance, trust scope and SHA-256 |
| Evidence | contact_endpoints | 24 | Synthetic `.test` endpoints, never live recipients |
| History | historical_purchase_orders | 1,200 | Completed purchases; not current demand/capacity usage |
| History | historical_receipts | 1,200 | Actual receipt date and rejected units |
| History | operational_events | 48 | Historical review events; not current capacity |
| Metadata | metadata | 9 | Snapshot, window, seed, version, currency and scope |

## 3. Important joins
- `sales_orders.order_id -> sales_order_lines.order_id`.
- `sales_order_lines.product_id -> bom.product_id -> components.component_id`.
- `sales_orders.plant_id -> plants.plant_id`.
- `inventory` and `inbound_shipments` meet demand on BOTH `plant_id, component_id`.
- `supplier_offers` meet demand on BOTH `plant_id, component_id`.
- `supplier_offers.supplier_id -> suppliers` gives origin country.
- `supplier_capacity` is a supplier-wide pool: aggregate across all offer rows.
- `qualifications` match supplier + component + plant, status and valid date range.
- Tariff matching uses supplier origin + destination plant country + component HS
  + planned import date. Policy intervals are inclusive and non-overlapping here.
- `documents.doc_id` connects policy and communication evidence by source IDs.
  Not every source ID has a SQL foreign key because documents are generated later;
  the supplied validation checks their existence and file hashes.

Qualifications may contain multiple approval-evidence rows for the same supplier,
component and plant (for example regular and expedited offers). Use a validity
existence check or resolve evidence explicitly; do not multiply demand or quantities
by joining duplicate evidence rows.

## 4. Views and safe starter queries
`v_open_component_demand` expands only OPEN orders through the BOM and groups by
plant/component. It is gross demand, not a procurement recommendation.
`v_available_inventory` calculates currently usable stock; it is not a reservation
system and does not account for your future approved plans.

```sql
SELECT * FROM metadata;
SELECT plant_id, component_id, demand_pieces
FROM v_open_component_demand
ORDER BY plant_id, component_id;
SELECT order_id, status, due_date FROM sales_orders WHERE plant_id='PL01';
SELECT offer_id, supplier_id, price_per_quote_unit, quote_unit,
       pieces_per_quote_unit, freight_per_piece_inr
FROM supplier_offers WHERE component_id='C01' AND plant_id='PL01';
```
Save your own audit queries and findings with source IDs. The assignment expects
analysis of contradictions and missing information, not a screenshot of row counts.

## 5. Calculation contract
1. Demand per order/component = order quantity * BOM quantity. Ignore CANCELLED
   and SHIPPED orders. Do not join a supplier offer before aggregating demand:
   that can multiply demand by the number of available offers.
2. Production start deadline = order due date minus plant production calendar days.
3. Available inventory = on_hand - reserved_elsewhere - quarantine. The supplied
   reservations belong to commitments OUTSIDE these OPEN orders. Do not reserve
   the same stock twice when allocating it to multiple orders.
4. Usable inbound must be CONFIRMED and arrive by the order's production deadline.
   Subtract once and allocate chronologically; a plant-wide total alone can hide
   an order arriving before supply. There are no cross-plant transfers in the MVP.
5. Shortfall = max(0, demand - usable stock - timely confirmed inbound), after
   checking allocation across individual deadlines. Overbuy is allowed only when
   justified by MOQ/multiples, recorded explicitly and fully included in cost.
6. Normalized price INR/PC = price_per_quote_unit / pieces_per_quote_unit * valid
   FX rate. `fx_rates.valid_on` must equal the snapshot business date. Unknown unit
   conversion or FX means clarification/blocking, not a guessed value.
7. Landed INR/PC = normalized price + freight_per_piece_inr + tariff.
   Tariff = normalized price * applicable tariff rate. Freight is excluded from the
   exercise customs value. Domestic origin/destination pairs have zero tariff.
8. Policy POL-BASE is effective through 14 November; POL-NEW is effective from
   15 November for CN -> IN / HS 8542. The import date determines which applies.
   No matching policy means zero under this exercise's explicit operating rule.
9. Capacity is total supplier spare pieces for the whole planning window, across
   components/plants/modes. It already excludes external commitments. Check both
   supplier pool and offer_cap_pieces. Do not subtract historical POs again.
10. A positive allocation must meet MOQ and quantity % order_multiple == 0. A
    zero allocation does not trigger MOQ. Qualifications must be approved and valid
    on arrival; offers must be valid when ordering at the snapshot clock. Capacity
    older than 7 days is stale and needs reconfirmation. Use calendar dates, not the
    execution host's clock.
11. Pre-event baseline = affected shortages bought with incumbent regular offers
    OF001/OF005 and zero tariff. Disruption baseline = identical procurement at the
    new rate. Compare the same covered demand. Savings = disruption - candidate;
    extra cost = candidate - pre-event. Buying nothing is not a saving.
12. Default extra-cost authority limit is INR 600,000. Changing it is a scenario
    input, not permission to approve. A plan that fits the limit still needs an
    authenticated approver and validation at commit time.

## 6. One small calculation example (not a solution)
A generic approved offer quotes INR 12,000 for a 100-piece reel, freight INR 8 per
piece, with an applicable 20% tariff. Normalized price is INR 120; tariff is INR 24;
landed cost is INR 152 per piece. Buying 200 pieces costs INR 30,400. Whether those
200 pieces are useful still depends on capacity, approval, stock and deadlines.

## 7. Evidence precedence and deliberate ambiguity
Approved operating rules and applicable policy define authority. Current structured
qualification/capacity records provide confirmed operational facts. A supplier's
message may be indicative, old or malicious. An email saying '6000 possible' does
not replace a confirmed capacity of 2500. Historical events do not supersede the
current register. Always retain timestamps and sources when explaining conflicts.
Supplier on-time/quality summary fields are synthetic declared indicators, not
calibrated forecasts or necessarily exact aggregates of the sampled history.
Students can calculate empirical performance and explain any disagreement.

## 8. Scenario mechanics
Each SCxx JSON is independent and starts from the original database. `overrides`
are exact table/row/field changes. `scripts/apply_scenario.py` copies the base and
applies ONLY those top-level overrides. It refuses to overwrite an existing run.
`runtime_fault`, `user_request`, identity, concurrency and AFTER_PROPOSAL mutations
must be injected by your own test harness. Static application alone does not test
those cases. Preserve the original source files; SQL message overrides are the
scenario's new communication evidence even when the original file remains intact.

## 9. Model boundaries
This is a single-window classroom model. No real customs compliance, live news/GPS,
continuous transport routing, cross-plant transfers, factory-line scheduling, demand
forecasting or real purchase/payment execution is supplied. You may add features
but must identify assumptions, additional data and demonstrated behaviour.

## 10. Reproducibility
Python standard library only for bundled utilities. Seed 42 reproduces CSVs, SQL,
scenario specifications and document bytes. A SQLite file's raw bytes need not be
portable across SQLite versions; compare logical rows/content. Your application
should import the snapshot into its own runtime database and add its own state
schema for incidents, plans, validations, approvals, reservations and notifications.
