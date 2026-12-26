# SetuForge Electronics - Product Specification

Version: 0.1 MVP

## 1. Client problem

The tariff event changes the cost of two critical components. Operations must
trace the affected customer promises, compare feasible supply alternatives,
validate a recovery plan, obtain authorized approval and retain evidence.

The source snapshot contains 113 open orders, 18 suppliers, 30 components, 12
products and 20 scenarios. The MVP uses the business clock in the supplied
brief, not the machine clock.

## 2. Users and permissions

| Role | Allowed | Forbidden |
|---|---|---|
| Analyst | Investigate, retrieve evidence, propose plans, submit a chosen plan with rationale for approval | Approve, reserve, send commitment |
| Approver | Manage the cross-incident Approval Queue; review, approve/reject within authority, or request re-plans with audit notes | Approve over authority or stale plan |
| Viewer | Read dashboards and ask questions | Any write, approval or notification |
| Administrator | Provision users and assign roles (`ADMIN`, `ANALYST`, `APPROVER`, `VIEWER`); manage access, FX exchange rates (`GET`/`POST /admin/fx-rates`), and provider configuration; operate protected role boundaries; authorize audited executive over-authority overrides (≥10-char justification note) when extra-cost authority is the sole rule failure | Bypass non-authority business validation |

Public self-service signup is disabled. Only an `Administrator` may provision
new workspace accounts and assign or update privileges.

### Brief persona → RBAC role mapping

| Brief Persona | App RBAC Role | Access Summary |
|---|---|---|
| Operations Analyst | `ANALYST` | Investigate incidents, review evidence, propose & submit plans |
| Procurement Planner | `ANALYST` | Compare offers, MOQ/multiples, tariffs, and submit plans |
| Plant Planner | `ANALYST` | Inspect plant shortfalls, deadlines, and inbound schedules |
| Approver | `APPROVER` | Cross-incident Approval Queue; approve/reject/re-plan within cap |
| Read-only Operations User | `VIEWER` | Read dashboards, Live Data, saved plans, and read-only Assistant |
| System / Governance Admin | `ADMIN` | Users, roles, FX rates, authority cap, incident resolution, audited override |

## 3. MVP goals

- Identify the affected orders, components and shortages.
- Produce a traceable candidate plan.
- Independently validate cost, capacity, qualification, timing, units and authority.
- Persist proposal, validation and approval state.
- Answer grounded operations questions with evidence IDs.
- Track tool/model usage and notification status.
- Complete low-risk/read-only flows automatically and escalate only critical or
  commitment decisions.
- Surface an executive Overview control room showing revenue/margin at risk,
  multi-plant component shortfalls and tariff-free recovery readiness, active
  open incidents with drill-down to the Incident Room, impacted/recovery
  suppliers with historical vs. stated OTD, and live governance state.
- Provide a cross-incident Approver Workbench that distinguishes committed
  revenue protected (`APPROVED` plans) from pending exposure.
- Expose dynamic, non-secret runtime health/readiness indicators for the backend
  API, LLM configuration, and Supabase connectivity.

## 4. User journeys

1. User or event starts the declarative workflow.
2. Investigate Agent retrieves structured and document evidence.
3. Impact Agent calculates demand, deadlines, usable supply and shortfall.
4. Propose Agent creates a versioned allocation plan.
5. Validate and Risk Agent independently checks the plan and classifies the outcome.
6. Low-risk/read-only results complete automatically; commitment or critical cases escalate.
7. Analyst reviews draft plans in Incident Room and explicitly submits one plan with rationale into the approval queue.
8. Authenticated approver reviews all pending requests across incidents in the Approvals workbench and approves, rejects, or requests a re-plan.
9. Backend revalidates and commits exactly once.
10. Notification worker sends only to an allowlisted recipient.
11. Viewer asks read-only questions through the assistant.

## 5. Functional requirements

| ID | Requirement | Acceptance |
|---|---|---|
| FR-001 | Trace incident impact | Open orders and component demand are shown with source IDs |
| FR-002 | Calculate supply gap | Inventory and timely confirmed inbound are subtracted once |
| FR-003 | Normalize costs | Units and authorized FX are required before comparison |
| FR-004 | Validate plans | Capacity, MOQ, per-component timing, qualification and authority are checked; over-authority-only plans escalate to `ADMIN` for audited executive override |
| FR-005 | Version plans | Revisions are distinguishable and stale versions cannot commit |
| FR-006 | Enforce authorization | Only admins provision users/roles; backend role checks protect approval and writes |
| FR-007 | Persist approval | Decision survives restart and duplicate replay |
| FR-008 | Ground assistant | Uses 8 read-only semantic tools over live Supabase tables plus cleaned RAG docs; resolves IDs and natural names bidirectionally (e.g., `PL01` ↔ `Pune Assembly`, `C01` ↔ `Control MCU`), supports 6-turn conversation memory, cites SQL/document source IDs, and declines unsupported conclusions |
| FR-009 | Track usage | Combined planner + synthesizer `input_tokens`, `output_tokens`, `latency_ms`, and `estimated_cost_inr` are persisted to `assistant_usage` per query |
| FR-010 | Handle failure | Notification failure does not roll back approval |
| FR-011 | Declarative routing | Agent status selects automatic, revise, blocked or human-escalation path |
| FR-012 | Bounded RAG | Document retrieval returns provenance and cannot trigger writes |
| FR-013 | Control-room overview | Dashboard shows revenue at risk, all-plant shortfalls, active incidents, impacted suppliers, and live governance read-only |
| FR-014 | Incident Room workspace | Inline decision strip, live 4-stage stepper, pinned **Committed Recovery Plan** banner and auto-loaded hydrated impact when a plan is approved, read-only Committed Execution Receipt (replacing Approve/Reject buttons), guarded re-run / disabled when `RESOLVED`, role-aware approval gating, and 4-stage interactive SVG supply-flow map |
| FR-015 | Multi-incident Approver Workbench | Analysts explicitly submit chosen plans with rationale (`POST /plans/{id}/submit`); Approvers/Admins manage a cross-incident queue (`GET /approvals/queue`) hydrated with live revenue/shortfall/cutoff facts, guardrails, audit notes, and Approve/Reject/Re-plan actions. Approving a plan blocks double-approval, marks sibling pending plans `SUPERSEDED`, and transitions the incident to `PLAN_APPROVED`. The top **Revenue protected** KPI counts committed revenue deduplicated across `APPROVED` plans while displaying pending exposure separately in the subtext |
| FR-016 | Dynamic runtime readiness | `GET /health` reports non-secret API, LLM, and Supabase readiness (`supabase_configured`, `llm_configured`, `llm_model`); `.env` LLM changes refresh live without restarting the backend, and UI badges update dynamically |
| FR-017 | Live Data Explorer | Tabbed, searchable, filterable, sortable, paginated read-only view (`GET /live-data`) across all 3 plants (no 20-row cap) covering Open Orders, Inventory (with usable stock), Supplier Offers (tariff-gated landed INR/pc), Inbound Shipments, Suppliers & Capacity (remaining spare vs. reserved), Committed Reservations, and Disruptions with CSV export |

## 6. User-visible states

`PROPOSED` is not approved. `PENDING_APPROVAL` means an analyst has explicitly
submitted a plan into the Approval Queue for human decision; it is not yet
committed. `REPLAN_REQUESTED` means an approver returned a plan with feedback
for revision. `SUPERSEDED` marks a sibling pending plan automatically replaced
when another plan for the same incident was approved. `APPROVED` is not
purchased. `PLAN_APPROVED` means an incident now has a single committed
recovery plan with modeled reservations written — it remains open for
notification/fulfillment tracking until an `ADMIN` marks it `RESOLVED`.
`COMMITTED` means the modeled reservation was written, not that physical
delivery occurred. Notification states are kept distinct:
`PENDING` → `RETRY` → `ACCEPTED` *(provider API accepted; read unconfirmed)* →
`DELIVERED` → `ACKNOWLEDGED` *(recipient read/ack confirmed)*, or `FAILED`.
When a plan is approved, alerts are queued only for
approved recipients in `ALLOWED_NOTIFICATION_RECIPIENTS` (`.test` placeholders
are blocked). An `APPROVER` or
`ADMIN` can click **Send Telegram** to process the queue right away, or let the
background worker (`scripts/notification_worker.py`) send messages automatically.
If sending fails, it retries on its own and never cancels the approved plan; live
messages only go out once Telegram or webhook credentials are set in `.env`.
Low-risk/read-only flows may end automatically,
whereas any incident plan with allocations routes to `HUMAN_REQUIRED`.
`ESCALATE` means a human decision is required before a consequential action, not
that an agent failed silently. In the Approval Queue, **Revenue protected**
represents committed protection across `APPROVED` plans (deduplicated per
incident), separate from **pending exposure** and Overview **revenue at risk**.

## 7. Business rules

Use the supplied `DATA_GUIDE.md`, `documents/02_operating_rules.md`, and
`docs/COSTING_AND_CALCULATIONS.md` as the authoritative calculation contract.
RAG retrieves explanatory evidence, while Supabase/Postgres supplies structured
facts. Tariffs apply only when an offer's `import_date` falls within the
policy's effective window, and extra cost vs. authority cap is always measured
against the true zero-tariff `REGULAR` pre-disruption baseline (capturing
tariffs, switching premiums, and expedite freight). Planning enforces shared
supplier spare capacity across components, and atomic approval revalidation
checks committed reservations (plus the plan being approved) rather than
historical drafts. The LLM cannot create prices, capacities, quantities,
approvals or missing exchange rates.

## 8. Facts, assumptions, unknowns & success metrics

- **Facts:** Live operational data lives in Supabase PostgreSQL 17 (38 tables,
  RLS enabled); `EVT001` affects 8 open orders (`₹8.40 Cr` revenue, `9,000` pcs
  shortfall); `OF002` imports pre-tariff (`0%`), `OF001`/`OF005` incur `+20%`.
- **Assumptions:** Calendar-day deadlines (`due_date - production_days`),
  `USD/INR = 84.0` for benchmark cost planning, 7-day capacity freshness window,
  default extra-cost authority `₹6,00,000`, and `10%` retry overhead in 30-day
  projections.
- **Unknowns / open questions:** Live recipient read/acknowledgement for Telegram
  alerts (tracked separately from `ACCEPTED`), automated daily official FX feed
  integration, and post-MVP ERP/PO execution.
- **Success metrics:**
  - Feasibility & correctness: `20/20` scenarios `PASS` (`evidence/scenario_results.csv`),
    zero over-allocation across shared pools, zero silent `fx=1.0` defaults.
  - Governance: `100%` of write endpoints block `VIEWER` (`403`), `approve_plan`
    revalidates live authority, inventory, MOQ/multiples, and capacity freshness.
  - Latency & cost: Measured in `evidence/model_usage.csv` and
    `evidence/COST_ASSUMPTIONS.md`, well under the `₹500` dev spend ceiling.

## 9. Scope and limitations

The MVP does not perform real purchase orders, payments, customs filings,
continuous transport tracking, cross-plant transfers or factory-line scheduling.
The Pinecone index is evidence retrieval, not a system of record.
