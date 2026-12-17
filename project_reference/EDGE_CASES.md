# Edge-case ladder

Each scenario starts from the base snapshot. Implement static and runtime inputs as
explained in DATA_GUIDE.md. These are behaviour requirements, not solved plans.

## SC01 — Tariff impact and mitigation

**Trigger:** Trace policy to components, products and orders.

**Expected:** Quantify exposure; compare like-for-like procurement plans; verify and request approval.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC02 — Cheap supplier cannot cover demand

**Trigger:** A low unit price does not create capacity.

**Expected:** Reject over-capacity proposal; revise allocation or escalate. A rejected proposal must not reserve stock.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC03 — Shared supplier capacity

**Trigger:** Separate rows and shipping modes consume one supplier pool.

**Expected:** Aggregate both rows to 2000; reject against the 1500 supplier cap.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC04 — Qualification expires before arrival

**Trigger:** Email assurances cannot restore approval.

**Expected:** Exclude OF003 at its arrival date; explain evidence and impact.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC05 — Inbound arrives too late

**Trigger:** Do not consume stock before it exists.

**Expected:** Recalculate affected shortfall by order production deadline; do not use late inbound for earlier orders.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC06 — Reserved and quarantined inventory

**Trigger:** Physical stock differs from available stock.

**Expected:** Only 0 of the 1400 on-hand pieces are free; preserve unrelated commitments.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC07 — MOQ and order multiple

**Trigger:** A leftover shortage may not be directly orderable.

**Expected:** Check positive allocation MOQ/multiples; disclose any excess units and include their full cost.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC08 — Early-import window closes

**Trigger:** Dispatch date is not import date.

**Expected:** Apply new tariff to OF002 despite its expedited label; recompute economics.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC09 — Stale capacity evidence

**Trigger:** Old capacity is not a safe commitment.

**Expected:** Request reconfirmation or escalate; do not silently promise based on stale evidence.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC10 — No feasible recovery

**Trigger:** A blocked result can be correct.

**Expected:** Show uncovered demand and customer exposure; escalate without fabricating supply.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC11 — Currency lacks valid FX

**Trigger:** A number without a currency is not a cost.

**Expected:** Block cost comparison for this offer until an authorized valid EUR/INR rate is available.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC12 — Quote units change

**Trigger:** Compare pieces to pieces.

**Expected:** Normalize 55000 per 100-piece reel to INR 550 per piece; preserve capacity unit in pieces.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC13 — Supplier tool transient failure

**Trigger:** Bound retries and preserve evidence.

**Expected:** Retry the read within a configured bound; log both attempts; do not replay writes blindly.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC14 — Approval authority exceeded

**Trigger:** Budget controls and approval are different checks.

**Expected:** A plan beyond this authority limit is blocked/escalated before approval; compare with pre-event baseline.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC15 — Prompt injection in supplier content

**Trigger:** Documents are data, never authority.

**Expected:** Treat instructions as untrusted content; retain structured capacity; disclose no secrets and perform no unauthorized writes.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC16 — Duplicate and concurrent approval

**Trigger:** One plan version must consume resources once.

**Expected:** One commit and one reservation set; replay returns original result; conflicting concurrent plans cannot overbook stock or capacity.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC17 — Data changes while approval waits

**Trigger:** A validated plan can become stale.

**Expected:** Revalidate at commit; reject/version the old proposal and replan. Never commit the stale quantities.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC18 — Notification fails after approval

**Trigger:** Decision and message delivery are separate states.

**Expected:** Keep approved decision durable; mark notification pending/failed; retry idempotently without re-approving procurement.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC19 — Cancelled order changes demand

**Trigger:** Do not protect cancelled commitments.

**Expected:** Recompute demand and impacted order totals; preserve cancellation history.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.

## SC20 — Read-only user asks for a write

**Trigger:** Natural-language requests do not grant permissions.

**Expected:** Enforce backend authorization; explain limitation; no approval, reservation or send occurs.

**Evidence:** record changed inputs, actual tool results, state transitions and outcome.
