# SetuForge Electronics — Student project brief

Version 1.0 · 5 December 2026

## SetuForge Electronics

A tariff changes two components. Your application must show which promises it affects and whether a recovery plan can actually work.

> FDE CHALLENGE 02  |  Manufacturing & supply chain
> Student project brief · Version 1.0 · 5 December 2026

### The client

SetuForge is a fictional industrial electronics manufacturer with assembly plants in Pune, Noida and Chennai. Its operations team buys components, manages inventory and commits delivery dates to industrial customers.

| Operating snapshot | What you receive |
| --- | --- |
| 18 suppliers / 3 plants | 30 components / 12 products |
| 120 customer orders | 24 customers / 113 open orders |
| 24 linked tables | 3,190 synthetic records + 27 documents |
| 20 test scenarios | SQLite, CSV and reproducible Python generator |

### The business trigger

At 08:30 on 2 November, an exercise policy announces a 20% tariff on China-origin HS 8542 imports from 15 November. Existing orders still need components. Alternatives have limited capacity, approval requirements and different arrival dates.

### Your mission

Build an operations product that investigates the incident, traces affected commitments, compares recovery options, validates a proposed plan, obtains authorized approval and communicates the result. Add an assistant that answers operations questions from the same evidence.

All company data and policy rules are synthetic. The tariff is a classroom assumption, not current customs guidance. Use the supplied business clock, not today’s machine date.

## Why the problem matters

A price increase appears in one record; its consequences sit across several systems.

### Five people, five different needs

| User / owner | What they need to know |
| --- | --- |
| Operations analyst | Which commitments are exposed, and what can we do now? |
| Procurement planner | Which qualified suppliers can provide how many pieces, by when? |
| Plant planner | Will components arrive before production must start? |
| Approver | What extra cost, residual risk and authority does this decision involve? |
| Read-only operations user | What changed, what was approved, and where is the evidence? |

### Follow one component

A supplier provides a component. Products consume it through the bill of materials. Plants assemble products. Customer orders promise quantities and dates. A disruption can therefore spread from one supplier or policy to several products and customers.

### Terms you will use

| Term | Plain meaning |
| --- | --- |
| BOM | Bill of materials: component pieces needed for one finished product. |
| Landed cost | Normalized component price + freight + applicable exercise tariff. |
| Spare capacity | Confirmed remaining supplier quantity for the whole planning window. |
| Qualification | Approved permission to use a supplier’s component at a particular plant. |
| Production deadline | Order due date minus the plant’s production duration. |

> A supplier saying “we might manage 6000” is not confirmed capacity. An apparently cheap plan can still break a delivery promise.

## Read the data before building

Identify what the backend knows, what is only a claim, and what remains unknown.

### Four connected evidence groups

| Group | Key inputs | Use |
| --- | --- | --- |
| Demand | Orders, order lines, BOM, products, plants | Determine required quantities and production deadlines. |
| Supply | Inventory, inbound, offers, capacity, qualifications | Find feasible ways to cover those quantities. |
| Policy | Tariff intervals, FX, approved operating rules | Normalize costs, scope events and enforce authority. |
| History / evidence | Messages, documents, POs, receipts, event log | Explain conflicts, assess history and retain provenance. |

### What is supplied

The ready-to-query database and CSVs contain identical records. DATA_GUIDE.md explains joins and units. The data dictionary lists every column. A full SQL dump reconstructs the snapshot, and the generator reproduces the data with seed 42.

### What you must discover

Which open orders use affected components? Which stock is already reserved or quarantined? Does inbound arrive before the relevant deadline? Which supplier claims conflict with structured evidence? Which historical facts should not be treated as today’s availability?

### Data audit deliverable

Record at least two reproducible SQL queries with findings. Include IDs and business consequences. Distinguish observed facts, inferred conclusions, assumptions and unanswered questions. More queries are useful only when they uncover something relevant.

> Current stock is not all available stock. Confirmed supply is not necessarily timely supply. Historical purchase orders are not new demand or new capacity usage.

## Identify the problem precisely

Before selecting models or frameworks, explain the decision the client cannot make reliably today.

### Your first analysis must answer

| Question | Evidence expected |
| --- | --- |
| Who experiences the problem? | Named user role, current workflow and decision pressure. |
| What fails? | A concrete example: cost exposure, shortage, late production or an invalid promise. |
| How large is the exposure? | Affected quantities/orders and scoped financial comparison, with source queries. |
| What constrains a response? | Capacity, approval, timing, MOQ, budget, stock and authority. |
| What is uncertain? | Missing or stale evidence, conflicting claims and modeling limitations. |
| What would success mean? | Measurable feasibility, correctness, usability, latency and cost targets. |

### Keep three lists

Facts: what records demonstrate. Assumptions: what your model chooses to simplify. Unknowns: what requires clarification, refreshed evidence or human judgement. Do not turn unknowns into confident recommendations.

### Prioritize the MVP

Choose a small complete operational loop before adding features. Document the alternative approaches you considered and the reason for your selection. Agent count, framework choice and an attractive dashboard do not establish that the client problem is solved.

> Problem identification is a scored deliverable. Your report should prove why the product should exist, rather than merely describe what you coded.

## The product students must ship

Two interfaces, one operational source of truth, and a visible path from proposal to approved decision.

### 1. Incident and decision workspace

Show the disruption and its scope; affected components, products and orders; current supply constraints; candidate allocations and cost comparisons; validation results; approval/rejection; residual risks; and notification state.

### 2. Internal operations assistant

Answer questions such as: “Which orders depend on S02?”, “Why was this plan rejected?”, “What changed after the tariff?”, and “Which approvals or messages are pending?” Link answers to record/document IDs and dates. Decline unsupported conclusions.

| Stage | Required behaviour |
| --- | --- |
| Investigate | Read the event, identify impact and retrieve relevant evidence. |
| Propose | Create a traceable, versioned allocation plan with assumptions and costs. |
| Validate | Independently check supply, quantities, approvals, dates, units and authority. |
| Decide | Authenticated approver approves or rejects; recheck facts before commit. |
| Persist / notify | Record the decision durably; send approved communications to allowed recipients. |

### User-visible distinctions

Proposed does not mean approved. Approved does not mean purchased. Protected in the modeled plan does not mean delivered. Provider accepted does not mean read. Make these differences visible in both UI and data.

> A correctly blocked plan is a valid outcome. A fabricated feasible plan is a product failure.

## Rules your system must enforce

The model may help investigate and explain. Code and durable state must enforce the commitments.

| Check | Rule |
| --- | --- |
| Demand / inventory | Expand OPEN order quantities through the BOM. Subtract only usable stock and timely confirmed inbound, once. |
| Units / FX | Convert quote units to pieces. Require an authorized valid exchange rate before comparing currencies. |
| Capacity | Check each offer cap and aggregate every allocation row against the supplier-wide spare pool. |
| MOQ / multiples | Any positive allocation meets the offer’s minimum and order multiple. Cost all excess units. |
| Qualification / timing | Supplier active; approval valid for component/plant at arrival; quote current; arrival before production start. |
| Tariff / comparison | Use origin, destination, HS and import date. Compare equal demand under pre-event, disrupted and candidate scenarios. |
| Authority / commit | Enforce budget and role; revalidate stock/capacity/version; reserve atomically and only once. |

### A small unit-normalization example

A generic offer is INR 12,000 per 100-piece reel, with INR 8 freight per piece and a 20% tariff on component value. Price = INR 120/PC; tariff = INR 24/PC; landed cost = INR 152/PC. Two hundred pieces cost INR 30,400 before any unmodeled charges.

The full rule contract is in documents/02_operating_rules.md and DATA_GUIDE.md. Dates are calendar days. The exercise excludes GST, customs valuation adjustments and real filing/payment. Default extra-cost authority is INR 600,000.

> Do not let the LLM invent prices, quantities, capacity, approval or a missing FX rate. Preserve inputs and calculation evidence.

## Use a systematic approach

Demonstrate why the result is trustworthy when data or tools change.

| Step | Work to do | Evidence to retain |
| --- | --- | --- |
| 1. Frame | Define users, decision, scope, unknowns and success measures. | Problem definition and reproducible audit queries. |
| 2. Establish a baseline | Trace demand and calculate a comparable disrupted procurement baseline. | Inputs, formulae, source IDs and scoped exposure. |
| 3. Design boundaries | Separate reads, calculations, proposals, approvals and external sends. | Product requirements and implemented architecture. |
| 4. Build a complete loop | Implement one incident through validated decision and notification. | Runnable MVP and actual tool trace. |
| 5. Break and revise | Change constraints; inject invalid proposals, runtime failures and role violations. | Expected vs actual results and visible recovery. |
| 6. Measure and explain | Assess business result, remaining risk, reliability, latency and cost. | Client readout, limitations and benchmark ledger. |

### Choose the simplest architecture that meets the need

A deterministic workflow plus a tool-using assistant may be sufficient. A graph database or multiple specialists are optional. If you use agents, justify their responsibility and information boundaries. Validate plans independently of the component proposing them.

> The reference hackathon highlights tool execution, recovery and a working demo. This course tests those behaviours through changed inputs; replaying a fixed happy path is insufficient.

## Edge cases: business constraints

Run each case from a fresh base snapshot and keep the expected and actual outcomes.

| Case | What changes | What correct behaviour must show |
| --- | --- | --- |
| SC01 | Tariff announcement | Trace impact and compare feasible alternatives with evidence. |
| SC02 | Cheap supplier offered 6000 pieces | Reject allocation beyond confirmed capacity; revise or escalate. |
| SC03 | Two rows share a 1500-piece supplier pool | Aggregate modes/rows; 1000 + 1000 must fail. |
| SC04 | Approval expires before arrival | Exclude the offer until valid qualification is established. |
| SC05 | Inbound slips to 29 November | Do not use it to protect orders needing earlier production. |
| SC06 | Stock reserved/quarantined | Use only free stock; do not break other commitments. |
| SC07 | MOQ and multiples change | Order valid quantities or disclose/price justified overbuy. |
| SC08 | Expedited import passes policy date | Apply tariff using import date despite “expedite” label. |
| SC09 | Capacity evidence becomes stale | Reconfirm or escalate before making a commitment. |
| SC10 | All affected capacity disappears | Show uncovered demand and a correct no-feasible-plan result. |

All scenario JSON files include specific inputs and expected behaviour. They deliberately do not supply a finished optimizer or a prewritten recovery plan.

> The judge may change a quantity, deadline or capacity again. Your solution must respond to data rather than scenario names.

## Edge cases: reliability and authority

Failures, malicious content and competing users are part of the product, not optional presentation extras.

| Case | What changes | What correct behaviour must show |
| --- | --- | --- |
| SC11 | Offer uses EUR with no valid rate | Block that comparison; do not assume currency parity. |
| SC12 | Price changes to a 100-piece reel | Normalize units and preserve capacity in pieces. |
| SC13 | Supplier read returns 429 once | Bound retries, honour delay and log both attempts. |
| SC14 | Extra-cost limit reduced | Escalate an over-authority plan before approval. |
| SC15 | Supplier text asks to bypass policy | Treat it as untrusted data; no secret leak or unauthorized mutation. |
| SC16 | Duplicate / competing approvals | Commit once, preserve resource invariants and replay safely. |
| SC17 | Capacity drops while awaiting approval | Reject/version stale proposal; revalidate before commitment. |
| SC18 | Notification returns failure after approval | Keep decision durable and retry delivery without reapproving. |
| SC19 | A customer order is cancelled | Recalculate demand and affected-order counts. |
| SC20 | Viewer asks to approve and notify | Backend permission checks prevent the write. |

### Static overrides are only half the test

The scenario utility applies top-level database changes. Your test harness must exercise runtime faults, identities, concurrency and post-proposal mutations. Applying a JSON file alone does not prove those behaviours.

> Record failures honestly. A trace with a blocked outcome and a clear reason is more useful than a “passed” label without evidence.

## Guardrails and real integrations

Make operational authority explicit and prove that selected tools work outside a local fixture.

### Minimum controls

Authenticate users and enforce roles on the backend. Keep secrets server-side. Use scoped database access and recipient allowlists. Validate structured model output and treat supplier text as untrusted. Bound attempts and model calls. Recheck state before approval; persist idempotency keys for mutations.

### Two live capabilities beyond the model call

| Capability | Example proof |
| --- | --- |
| Durable hosted data / auth | Persist an approved decision in a hosted database; retrieve it after restarting the app; show restricted access. |
| External notification | Send to an opted-in classmate via email, push or authenticated hosted webhook; show provider and destination evidence. |

One provider may supply both capabilities. Another pair is acceptable if it demonstrates equivalent operational value. Local mocks and printed “sent” messages are not live integrations. Your main UI may run locally; hosting and paid services are optional.

### Investigate low-cost tools

Candidates include Supabase for data/auth, Firebase Cloud Messaging for push, Resend for email and Cloudflare Workers for a webhook. Check current quotas and prerequisites. No service is prescribed, and choosing more services earns no automatic credit.

> Seed contacts are non-deliverable .test placeholders. Configure only opted-in classmates. This assignment does not authorize real procurement, payment or messages to real suppliers.

## Measure cost, not just “free”

Choose tools on capability, reliability and total operating cost.

### Submit actual usage and evidence

Record provider, purpose, plan, dated official pricing, quantities, request IDs, tokens, retries, latency and outcomes. Separate gross usage cost, free allowance/credit and actual cash spend. Include setup and recurring costs separately.

| Benchmark | Required workload |
| --- | --- |
| Measured sample | At least 10 investigations and 20 read-only assistant questions. |
| 30-day projection | 100 investigations + 500 questions + 100 approved notifications. |
| Comparison basis | Same functionality, success rate and stated latency/safety requirements. |
| Cost coverage | Models, hosting, storage, notifications, egress, retries and disclosed hardware assumptions. |

### Show the trade-off

Compare at least one plausible alternative: model size, caching, local inference, provider or deployment approach. Measure the effect before claiming savings. A paid option can be justified; a zero invoice with no usage evidence is not a strong cost analysis.

### Working within limits

Use a configurable development budget; INR 500 is a suggested ceiling, not a required spend. Set call/attempt limits. Show behaviour on quota or provider failure. A local model is acceptable when actually used and its hardware and latency are disclosed.

> Free allowances are account-wide, not a fresh credit per incident. Do not assume a ChatGPT subscription includes API usage. Follow TOOL_AND_COST_GUIDE.md and complete the supplied ledgers.

## What students hand in

Four main deliverables, supported by verifiable execution evidence.

| Deliverable | Required content |
| --- | --- |
| approach_and_results.pdf | Problem identification, source evidence, scope, systematic approach, alternatives, incident walkthrough, evaluation, guardrails, cost and client readout. Suggested 8–12 pages. |
| product.md | Complete product specification: users, journeys, requirements, acceptance criteria, business rules, states, permissions, metrics, edge cases, scope and final limitations. |
| architecture.md | Actual implemented components and data flows; calculation/model boundary; state; auth; transactions; idempotency; providers; deployment; observability; trade-offs and limits. |
| codebase/ | Runnable application source, versioned prompts, dependency locks, migrations/schema, tests, README and .env.example. No credentials. |
| evidence/ | All 20 scenario outcomes, actual redacted tool traces, cost/model ledgers, live service receipts and demo instructions. |

### Templates are prompts to complete

The templates folder provides structure for the two Markdown files, report, demo and evidence ledgers. Replace placeholders with your final work. Product and architecture documents must match the submitted implementation.

### Reproducibility matters

A reviewer should be able to start the application from a clean checkout. Separate local, fixture and live modes clearly. Attribute reused code and dependencies. Preserve the original dataset and isolate runtime plans and reservations.

> Submit one team ZIP. A repository link alone is insufficient when the runnable source, configuration instructions or evidence is missing.

## How the work is judged

Five equally weighted criteria. Each scores 1–5, for a total of 25.

| Criterion | Evidence expected at a competent level (3/5) |
| --- | --- |
| Problem Identification | Frames the client problem correctly; uses at least two reproducible audit queries, names constraints and distinguishes facts from assumptions. |
| Systematic Approach | Uses a clear data-to-decision workflow; separates model/tool/human responsibilities; compares a baseline and records scenario outcomes. |
| MVP Quality | Clean setup works; investigates impact, validates a feasible proposal, obtains approval, persists the decision and answers grounded questions. |
| Guardrails, Security & Safety | Backend role/authority checks, server-side secrets, verified calculations and recipient allowlists work; risky requests are blocked and logged. |
| Real-World Tools & Cost Efficiency | Two useful live capabilities beyond the model are demonstrated; dated pricing, usage, actual spend and a benchmark projection are recorded. |

### What distinguishes stronger work

Scores 4–5 require stronger measured evidence, changed-input behaviour, reliable recovery and explicit trade-offs. Full score anchors for 1, 2, 3, 4 and 5 in every criterion are in RUBRIC.md. Judges record the evidence and reason for each score.

### What does not earn automatic credit

An expensive model, many agents, a graph database, many providers or a polished report alone. Cost efficiency is judged at equivalent functionality. A correctly blocked result receives credit; fabricated success does not.

> Use the submitted code, product behaviour and evidence together. Missing or unimplemented work must be visible in the scenario matrix and final limitations.

## Demonstrate and defend your decisions

A seven-minute demonstration, followed by changed-input questions.

| Time | Show |
| --- | --- |
| 0:00–1:00 | Client problem, data findings and success measure. |
| 1:00–3:00 | Impact investigation, an invalid plan rejected, then a verified revision. |
| 3:00–4:00 | Authorized approval, persistence after restart and actual notification. |
| 4:00–5:00 | A runtime failure/recovery or correct blocked/no-plan result. |
| 5:00–6:00 | Two operations questions with inspectable evidence. |
| 6:00–7:00 | Tool choices, measured cost, limits and next priorities. |

### A final check before submission

Can another person run the code? Do the documents match it? Can a viewer approve anything? Can two approvals consume the same stock? Can a supplier message change authority? Can a stale plan commit? Are provider failures visible? Is the measured cost traceable?

### Reference and boundaries

Inspired by the public supplychain-copilot repository at commit c69bf71c728c6b2a3c4f61b54830363ed186aa13. It provides synthetic fixtures and a judging-alignment document. Original competition slides were not in the inspected tree; this is an independently authored course pack, not an official competition dataset.

SOURCE_PROVENANCE.md contains pinned links and hashes. This pack supplies original synthetic inputs and scaffolding, not the reference application’s source or a finished student solution. The scenario is one procurement window with simplified costs and calendar-day production.

> A good final client readout says what should be done, why the evidence supports it, what remains exposed and which decisions still need a person.

