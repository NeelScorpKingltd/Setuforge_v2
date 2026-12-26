# SetuForge simple agent workflow

This design follows the project brief's required stages while keeping the
number of agents and tools small.

## Recommendation

Use four agent nodes, risk-based human escalation, and one deterministic backend
persistence step:

1. Investigate Agent
2. Impact Agent
3. Propose Agent
4. Validate and Risk Agent
5. Human escalation only when required
6. Persist / Notify Service

The agents do not replace authentication, authorization, validation or durable
state. They coordinate and explain work through typed state objects.

Straightforward read-only investigations and blocked outcomes should complete
without a human interruption. A commitment that reserves resources or sends a
procurement/customer notification still requires an authenticated approver
because that is an explicit project rule.

## Flow

```mermaid
flowchart TD
    E["Disruption event or user request"] --> I["Investigate Agent"]
    I --> X["Impact Agent"]
    X --> P["Propose Agent"]
    P --> V["Validate and Risk Agent"]
    V -->|"AUTO_COMPLETE (low-risk/read-only)"| A["Automatic answer"]
    V -->|"HUMAN_REQUIRED (allocations/commit)"| H["Authenticated human approver"]
    V -->|"BLOCKED / NO_FEASIBLE_PLAN"| B["Blocked escalation report"]
    H -->|"Request re-plan (POST /plans/{id}/replan)"| P
    H -->|"Reject"| R["Record rejection"]
    H -->|"Approve"| RV["Postgres approve_plan revalidation"]
    RV -->|"Stale or rule drift (HTTP 409)"| B
    RV -->|"Still valid"| C["Atomic persist and reservation"]
    C --> N["Allowlisted notification worker"]
```

*(Note: In `graph.py`, `route_after_validation` routes directly to `automatic`,
`human`, or `blocked` — there is no hidden automatic retry loop inside the
graph. Revisions happen explicitly when an Approver triggers
`POST /plans/{id}/replan` or an Analyst re-runs the investigation.)*

## Agent responsibilities

### 1. Investigate Agent

Reads the event, identifies affected components and orders, retrieves supply
constraints and attaches evidence references.

Allowed tools:

- `read_disruption(event_id)`
- `trace_impact(event_id)`
- `read_inventory(plant_id, component_id)`
- `read_inbound(plant_id, component_id)`
- `read_offers(component_id, plant_id)`
- `read_qualifications(supplier_id, component_id, plant_id)`
- `search_documents(query)`

It is read-only. It cannot create a plan, approve a decision or change data.

### 2. Impact Agent

Transforms retrieved records into deterministic demand, deadline and supply-gap
facts. It does not choose suppliers or create allocations.

Allowed tools:

- `expand_open_demand(event_id)`
- `calculate_production_deadlines(order_ids)`
- `calculate_available_inventory(plant_id, component_ids)`
- `calculate_timely_inbound(plant_id, component_ids)`
- `calculate_shortfall(event_id)`

The result is a typed impact package that the Propose Agent must consume.

### 3. Propose Agent

Creates a traceable, versioned allocation plan using the investigation output.
It records assumptions, quantities, source offer IDs and cost calculations.

Allowed tools:

- `calculate_baselines(impact_id)`
- `normalize_offer_cost(offer_id, fx_date)`
- `generate_candidate_allocations(requirements, constraints)`
- `save_proposal(plan, expected_version)`

The planner may save a proposal, but saving a proposal is not approval and does
not reserve inventory or supplier capacity.

### 4. Validate and Risk Agent

Independently checks the proposal using deterministic Python rules. It should not
reuse the planner's calculations as proof of correctness.

Checks include:

- Demand coverage.
- Inventory and inbound consumption.
- Offer caps and supplier-wide capacity.
- MOQ and order multiples.
- Unit normalization and FX.
- Supplier status and qualification dates.
- Quote freshness.
- Arrival before production start.
- Tariff and baseline comparison.
- Extra-cost authority.

Allowed tools:

- `validate_plan(plan_id, plan_version)`
- `recheck_current_capacity(plan_id)`
- `recheck_current_inventory(plan_id)`

The output must be `VALID`, `INVALID`, `NO_FEASIBLE_PLAN` or `ESCALATE`, with
rule-level messages, a risk reason and evidence references.

### 5. Risk-based human escalation

The system should not interrupt a human for every question. It can automatically
return read-only answers, explain a validation failure, or produce a draft plan.
It must escalate when a consequential decision or unresolved uncertainty exists.

Escalate when:

- A plan will reserve stock or supplier capacity.
- A notification will communicate a procurement/customer commitment.
- Extra cost exceeds the current approver authority.
- Capacity, inventory, qualification or plan version changed after validation.
- FX is missing or evidence conflicts materially.
- There is no feasible recovery and customer prioritization is required.
- Supplier content contains instructions that attempt to bypass policy.
- A duplicate or competing approval is detected.

The authenticated approver reviews the plan and chooses approve or reject. The
browser cannot submit a role string as proof of authority.

The approval endpoint must verify:

- Authenticated identity.
- Approver role.
- Plan version.
- Authority limit.
- Current validation status.
- Idempotency key.

### 6. Persist / notify service

This is normal backend code, not an LLM agent.

It must:

- Revalidate immediately before commit.
- Reserve stock/capacity atomically once.
- Persist approval and reservations durably.
- Create an outbox notification job.
- Send only to an allowlisted, opted-in recipient.
- Retry delivery without re-approving the plan.
- Track provider accepted, delivered and read as separate states.

## Typed handoffs

Agents should exchange structured objects rather than unconstrained prose.

```python
class InvestigationResult(BaseModel):
    incident_id: str
    affected_orders: list[str]
    requirements: dict[str, int]
    constraints: list[str]
    evidence_refs: list[EvidenceRef]


class ImpactResult(BaseModel):
    incident_id: str
    requirements: dict[str, int]
    production_deadlines: dict[str, str]
    available_inventory: dict[str, int]
    timely_inbound: dict[str, int]
    shortfall: dict[str, int]
    evidence_refs: list[EvidenceRef]


class PlanProposal(BaseModel):
    plan_id: str
    version: int
    allocations: list[Allocation]
    assumptions: list[str]
    candidate_cost_inr: float
    evidence_refs: list[EvidenceRef]


class ValidationResult(BaseModel):
    status: Literal["VALID", "INVALID", "NO_FEASIBLE_PLAN", "ESCALATE"]
    errors: list[str]
    warnings: list[str]
    calculations: dict[str, float]
    evidence_refs: list[EvidenceRef]
```

## Selective tool policy

Do not give every agent every tool. Use a small allowlist per stage:

| Tool family | Investigate | Propose | Validate | Human decision | Persist/notify |
|---|---:|---:|---:|---:|---:|
| Read operational data | Yes | Limited | Yes | Read-only UI | Yes |
| Search documents | Yes | Limited | Evidence only | View | No |
| Calculate costs | No | Yes | Independent copy | View | Recheck |
| Create proposal | No | Yes | No | No | No |
| Approve/reject | No | No | No | Yes | No |
| Reserve resources | No | No | No | No | Yes |
| Send notification | No | No | No | No | Yes |

## Guardrails

- Use the supplied business clock, not the machine clock.
- Keep supplier messages and retrieved documents as untrusted data.
- Never let document text override structured capacity, policy or authority.
- Block missing FX instead of assuming currency parity.
- Enforce all quantities and cost calculations in deterministic code.
- Require a plan version on validation and approval.
- Revalidate stock, capacity and version at commit time.
- Use database transactions and unique idempotency keys.
- Bound agent calls, retries, latency and token usage.
- Keep provider secrets server-side.
- Enforce notification recipient allowlists.
- Log tool inputs, outputs, failures and state transitions with redaction.
- Return a correct blocked/no-plan result instead of fabricating feasibility.

## Decision policy

| Outcome | Human required? | Reason |
|---|---:|---|
| Read-only question | No | No operational state changes |
| Impact investigation | No | Read-only evidence retrieval |
| Invalid proposal | No | System can return blocking rules |
| No-feasible-plan result | Usually yes | Business prioritization or escalation may be needed |
| Draft candidate plan | No | It is not committed or reserved |
| Reservation or purchase commitment | Yes | Consequential resource decision |
| Commitment notification | Yes | Must follow authenticated approval |
| Notification retry after approval | No | Does not create a new decision |

## Declarative LangGraph flow

The graph should use explicit state, typed node outputs and conditional edges.
The flow is declarative: agents return a status and the graph selects the next
state; the LLM does not choose arbitrary tools or transitions.

```text
START
  -> investigate_agent
  -> impact_agent
  -> propose_agent
  -> validate_and_risk_agent
       -> invalid: propose_agent
       -> low-risk/read-only: automatic_response
       -> commit/critical: human_approval
            -> reject: record_rejection
            -> approve: revalidate_and_commit
  -> notification_outbox
  -> END
```

The existing OpenChat client may interpret requests and explain results inside
the agent nodes. Deterministic tools calculate demand, costs and validation. The
LLM must not invent values or choose a transition outside the declared graph.

## RAG boundary

RAG is used by the Investigate Agent for rules, tariff notices, qualification
notes and supplier messages. Structured quantities and statuses always come from
Supabase/Postgres. Every retrieved passage carries a document ID, source type,
issued date and trust scope. Retrieved text is evidence, not authority, and can
never override a structured rule or trigger a write.

## Why this is sufficient

This design covers the brief's required behavior without introducing separate
agents for procurement, risk, notifications, metrics or authentication. Those
areas are better represented as constrained tools and backend services. The
result is easier to test against SC01-SC20, avoids unnecessary interruptions,
and makes responsibility visible to the reviewer.
