# SetuForge Electronics — Costing & Deterministic Calculations

This document is the single reference for how SetuForge computes demand shortfalls, landed costs, tariff applicability, baseline comparisons, authority caps, greedy recovery allocations, and executive KPIs. Every calculation in this document is **deterministic Python/SQL** — the LLM is never permitted to invent prices, FX rates, quantities, capacities, or baseline deltas.

Authoritative business contract: `documents/02_operating_rules.md`.

---

## 1. Demand, Supply & Net Shortfall (`setuforge_app.impact`)

For each disruption event (`event_id`):

1. **Production start deadline (calendar days):**
   `production_deadline = due_date - plant.production_days`
2. **Open demand:** Only `OPEN` sales orders create demand. Grouped by `(plant_id, component_id)`:
   `required_pieces = order_quantity × bom.pieces_per_product`
3. **Available inventory (usable once):**
   `available_pieces = on_hand_pieces - reserved_elsewhere_pieces - quarantine_pieces`
4. **Timely confirmed inbound (usable once):**
   Only shipments with status `CONFIRMED` and `expected_arrival_date <= production_deadline` are subtracted. `PENDING` and `CANCELLED` shipments are excluded.
5. **Chronological consumption:**
   Orders are processed in deadline order so earlier commitments consume usable stock and timely inbound first.
6. **Net shortfall:**
   `shortfall[plant_id:component_id] = max(0, remaining_unmet_demand)`
7. **Priority shortfall (separate planning target for `CUSTOMER_PRIORITY`):**
   Re-runs the same stock/inbound consumption giving `CRITICAL` and `HIGH` orders priority first. The normal `shortfall` above remains the source-of-truth incident impact.

---

## 2. Unit Normalization, FX, Tariff Gating & Landed Cost (`setuforge_app.rules` & `repositories.py`)

1. **Normalized INR price per piece:**
   - If `pieces_per_quote_unit <= 0` → error.
   - If `currency != "INR"` and `fx_rate` is missing (or `fx_rates.valid_on != snapshot_date`) → `resolve_fx_rate()` returns `None`, display views show `landed_cost_inr: null` with `fx_missing: true`, and validation blocks (`missing FX rate`). Non-INR rates are never silently defaulted to `1.0`.
   - `base_inr_per_piece = (price_per_quote_unit / pieces_per_quote_unit) × fx_rate`
   *(For `INR`, `fx_rate = 1.0`.)*
   - **Updating FX rates (MVP vs. Production):**
     - **MVP (available today):** An `ADMIN` can add or update authorized rates using `GET`/`POST /admin/fx-rates` or the **FX exchange rates** card in the Admin Panel. Rows are saved in `public.fx_rates` (`FX-<CCY>-<YYYY-MM-DD>`) and take effect on the very next request without restarting the server (thanks to the per-request cache).
     - **Production (recommended automation):** Run a small daily scheduled job (for example, `scripts/sync_fx_rates.py` via cron or Supabase `pg_cron`) that fetches official daily reference rates (such as RBI/FBIL or ECB) and upserts `USD`/`EUR` → `INR` rows stamped with `valid_on = today` and `source_doc_id = 'AUTO-FX'`. Keep the strict `valid_on == snapshot_date` check so that if the feed fails for a day, non-INR offers stay blocked (`fx_missing: true`) rather than silently using an old rate.
2. **Tariff applicability (`effective_tariff_rate`):**
   A matched `tariff_policies` row applies **only** when the offer's effective import date falls inside the policy window:
   - `effective_date_check = coalesce(nullif(import_date, ''), expected_arrival_date)` (ISO `YYYY-MM-DD`)
   - `effective_from <= effective_date_check <= effective_until` (open-ended when a bound is empty/`NULL`).
   - If `import_date < effective_from` (e.g., `OF002` imports `2026-11-11` before `POL-NEW` starts `2026-11-15`), `applied_tariff_rate = 0.0`.
   - Enforced identically in both `SupabaseOperationsRepository.candidate_offers` and `SQLiteOperationsRepository.candidate_offers`, as well as `approvals.py` live re-hydration.
3. **Landed cost per piece (INR):**
   `landed_cost_per_piece = base_inr_per_piece + freight_per_piece_inr + (base_inr_per_piece × applied_tariff_rate)`
   *(Tariff is applied strictly to the normalized base price, not freight. GST, insurance, FX fees, storage, and customs valuation adjustments are excluded in v1.)*

---

## 3. Baselines, Extra Cost, Savings & Authority Cap (`setuforge_app.rules`)

All cost comparisons evaluate **identical component demand** using zero-tariff landed costs:

1. **Pre-disruption baseline (`pre_disruption_baseline_cost`):**
   - For each `(plant_id, component_id)` (falling back to `component_id`), filter `offer_rows` with valid FX to `mode == "REGULAR"` (falling back to all modes only if no `REGULAR` offer exists).
   - Pick the **minimum** zero-tariff unit cost: `min(base_inr_per_piece + freight_per_piece_inr)`.
   - Sum `quantity_pieces × baseline_unit_cost` across all allocations in the plan.
   - *(On `EVT001`, this selects `OF001` at `₹530/pc` for `PL01:C01` and `OF005` at `₹220/pc` for `PL01:C02` — never the candidate's own offer prices.)*
2. **Disruption baseline (do-nothing benchmark):**
   Sourcing the same baseline offers (`OF001` / `OF005`) at the new applicable tariff (`₹630/pc` for `C01`, `₹260/pc` for `C02`).
3. **Candidate total cost:**
   `candidate_cost_inr = Σ (allocation.quantity_pieces × allocation.landed_cost_per_piece)`
4. **Extra cost vs. pre-disruption baseline (used for approver authority):**
   `extra_cost_inr = candidate_cost_inr - pre_disruption_baseline_cost`
   - Includes **all** tariff charges, **supplier-switching premiums**, **and expedite freight charges**.
   - **Authority gate & executive escalation:** If `extra_cost_inr > authority_limit_inr` (default `₹6,00,000`), validation appends `"candidate exceeds approver extra-cost authority"` and marks the plan `INVALID` / escalated. Standard `APPROVER` users cannot commit over-cap plans; when extra-cost authority is the **sole** failed rule, an `ADMIN` may execute an audited executive override (`override_authority: true` with a mandatory ≥10-character justification note prefixed `[EXECUTIVE AUTHORITY OVERRIDE]`). All other hard rules remain strictly non-overridable.
5. **Scenario savings vs. disruption baseline:**
   `savings_vs_disruption = disruption_baseline - candidate_cost_inr`
   *(Reported as avoided disruption cost, not booked profit.)*

---

## 4. Candidate Planning Strategies & Shared Capacity (`setuforge_app.planner`)

Only offers that are `supplier_active`, `qualification_valid` at arrival, `valid_until >= snapshot_date`, have fresh capacity evidence (`supplier_capacity.as_of` within 7 calendar days of `snapshot_date`, checked by `is_capacity_current()`), have a valid `fx_rate`, and arrive on or before their **per-`(plant_id, component_id)` deadline** (`ImpactResult.component_deadlines`, falling back to global `min(deadlines)` when absent) are eligible. Stale-capacity offers are skipped during planning with a note in `assumptions` and blocked by `validate_plan()` if submitted manually.

| Strategy | Sort key | Plan suffix |
| --- | --- | --- |
| `COST` | `(landed_cost, expected_arrival_date, supplier_id)` | `V1` |
| `DELIVERY` | `(expected_arrival_date, landed_cost, supplier_id)` | `V2` |
| `SUPPLIER_DIVERSITY` | `(supplier_id, landed_cost, expected_arrival_date)` | `V3` |
| `CUSTOMER_PRIORITY` | Same as `COST`, targeting `priority_shortfall` (`CRITICAL`/`HIGH` only) | `V4` |

**Constraints enforced per allocation:**
- `quantity <= min(offer_cap_pieces, remaining_supplier_capacity[supplier_id])`
- `quantity >= moq_pieces` (for positive allocations)
- `quantity` floored to a multiple of `order_multiple_pieces` in Pass 1; if a leftover shortage still remains, Pass 2 may round up to the smallest valid MOQ/multiple order within offer cap and supplier capacity, fully pricing all excess units and disclosing them in `assumptions` and `validate_plan()` warnings (`excess_pieces_<SKU>`).
- `remaining_supplier_capacity[supplier_id]` is **decremented across components** inside `CandidatePlanner.propose()` so shared spare capacity is never double-counted.

**Independent validation (`validate_plan`):**
Rebuilds offers from repository facts and checks MOQ, order multiples, offer cap, shared supplier capacity, active status, qualification, deadline (when `deadlines` is supplied to `CandidatePlanner.validate()`), quote freshness, 7-day capacity freshness, FX availability for `snapshot_date`, uncovered demand, and `extra_cost_inr <= authority_limit_inr`. At commit time, the Postgres `approve_plan` RPC re-checks the live authority cap, MOQ/order multiples, capacity date windows and 7-day freshness, and live usable inventory (against `plans.inventory_snapshot`) before writing reservations.

---

## 5. Worked Verification: `EVT001` (Snapshot `2026-11-02`, Tariff Effective `2026-11-15`)

### Eligible `C01` Offers (`PL01` shortfall = **6,000 pcs**)

| Offer | Supplier | Mode | Import Date | Applied Tariff | Landed Cost/pc | ETA | Cap | Cost Rank | Speed Rank |
| --- | --- | --- | --- | --- | ---: | --- | ---: | :---: | :---: |
| `OF003` | S02 (VN) | REGULAR | 2026-11-15 | 0% (VN) | ₹590 | 2026-11-16 | 2,500 | #1 | #3 |
| `OF002` | S01 (CN) | EXPEDITE | **2026-11-11** | **0%** (pre-Nov 15) | ₹600 | 2026-11-12 | 1,000 | #2 | #2 |
| `OF004` | S03 (IN) | REGULAR | 2026-11-10 | 0% (IN) | ₹615 | 2026-11-10 | 1,800 | #3 | #1 |
| `OF001` | S01 (CN) | REGULAR | 2026-11-17 | +20% | ₹630 | 2026-11-18 | 10,000 | #4 | #4 |

### Eligible `C02` Offers (`PL01` shortfall = **3,000 pcs**)

| Offer | Supplier | Mode | Import Date | Applied Tariff | Landed Cost/pc | ETA | Cap | Cost Rank | Speed Rank |
| --- | --- | --- | --- | --- | ---: | --- | ---: | :---: | :---: |
| `OF006` | S04 (IN) | REGULAR | 2026-11-11 | 0% (IN) | ₹250 | 2026-11-11 | 3,000 | #1 | #1 |
| `OF005` | S01 (CN) | REGULAR | 2026-11-17 | +20% | ₹260 | 2026-11-18 | 10,000 | #2 | #2 |

### Why `COST` and `DELIVERY` Converge to the Exact Same Cost

For `C01`, the top 3 cheapest and top 3 fastest offers are the **exact same 3 offers** (`OF003`, `OF002`, `OF004`), and their combined cap (`2,500 + 1,000 + 1,800 = 5,300 pcs`) is below the `6,000 pcs` shortfall — so both strategies exhaust all 3 (in different order) and spill `700 pcs` onto `OF001` (ranked #4 on both cost and speed). For `C02`, `OF006` dominates on both cost and speed and covers all `3,000 pcs`.

| Offer | Component | Qty (pcs) | Landed Cost/pc | Baseline Cost/pc | Delta/pc | Total Plan Cost | Extra Cost vs. Baseline |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `OF003` | C01 | 2,500 | ₹590 | ₹530 | +₹60 | ₹14,75,000 | +₹1,50,000 |
| `OF002` | C01 | 1,000 | ₹600 | ₹530 | +₹70 | ₹6,00,000 | +₹70,000 |
| `OF004` | C01 | 1,800 | ₹615 | ₹530 | +₹85 | ₹11,07,000 | +₹1,53,000 |
| `OF001` | C01 | 700 | ₹630 | ₹530 | +₹100 | ₹4,41,000 | +₹70,000 |
| `OF006` | C02 | 3,000 | ₹250 | ₹220 | +₹30 | ₹7,50,000 | +₹90,000 |
| **Total** | **C01 + C02** | **9,000** | — | — | — | **₹43,73,000 (₹43.73 L)** | **+₹5,33,000 (₹5.33 L)** |

- **Pre-disruption baseline:** `6,000 × ₹530 + 3,000 × ₹220 = ₹38,40,000` (`₹38.40 L`)
- **Disruption baseline (do nothing):** `6,000 × ₹630 + 3,000 × ₹260 = ₹45,60,000` (`₹45.60 L`)
- **`COST` (`V1`) & `DELIVERY` (`V2`):** `₹43.73 L`, extra cost **`+₹5.33 L`** (`89%` of `₹6.00 L` cap → **`VALID`**), savings vs. disruption baseline **`₹1.87 L`**
- **`SUPPLIER_DIVERSITY` (`V3`):** sorts by `supplier_id` first, picking `S01` (`OF002`: 1,000 @ ₹600 + `OF001`: 5,000 @ ₹630 + `OF005`: 3,000 @ ₹260) = **`₹45.30 L`**, extra cost **`+₹6.90 L`** (`115%` of `₹6.00 L` cap → **`INVALID`**)

*(Prior to the costing fix, two bugs distorted these figures: (1) `pre_event_total` summed the candidate's own zero-tariff unit costs, hiding switching premiums and expedite freight so both plans showed `Δ ₹1.70 L`; and (2) `candidate_offers()` ignored `import_date < effective_from`, wrongly applying +20% tariff to `OF002`.)*

---

## 6. Executive Revenue KPIs (No BOM Fan-Out)

- **Order-level revenue:** Computed from `sales_order_lines` **once per unique `order_id`** (`quantity × unit_revenue_inr`), never after joining `bom` directly (which would multiply revenue by BOM lines per product).
- **Overview — Revenue at risk:** Deduplicated revenue across open orders affected by active disruptions.
- **Approval Queue — Revenue protected (`APPROVED`):** Deduplicated (by `incident_id`) revenue across plans with status `APPROVED` (`revenue_protected_inr`, `approved_count`, `protected_orders`, `protected_critical_orders`).
- **Approval Queue — Pending exposure (`PENDING_APPROVAL`):** Deduplicated (by `incident_id`) revenue across plans awaiting decision (`pending_revenue_inr`, `pending_orders`, `pending_critical_orders`), displayed separately in the KPI subtext so committed protection is never confused with pending requests.
