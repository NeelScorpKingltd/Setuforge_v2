# [Product name] — Implemented architecture

Team: [name] | Code revision: [commit] | Updated: [date]

## 1. Architecture and decisions

[Include a component diagram. Map components to actual code locations and explain
why this architecture is proportionate to the MVP.]

## 2. Data model and provenance

[Source/import/runtime tables, entity relationships, snapshot versions, evidence IDs,
dates/units, migrations and source precedence. Include a relationship diagram.]

## 3. Read and write flows

[Trace one investigation, one question, one approval and one notification. Show
which operations are pure calculations, reads, proposals and durable mutations.]

## 4. Calculation and validation boundary

[Deterministic formulae, planner strategy, independent feasibility checks, competing
objectives and what the language model can/cannot modify.]

## 5. Workflow and recovery

[State diagram; checkpoints; crash recovery; stale-data revalidation; blocked/no-plan
results; bounded retries and externally visible outcome reconciliation.]

## 6. Authorization, concurrency and idempotency

[Identity source, backend permissions, authority limit, transaction/isolation or
optimistic locking, reservation invariants, unique keys and replay behaviour.]

## 7. API/tool contracts and external providers

[Inputs, outputs, schemas, failures, timeouts, limits, provider request IDs and modes.
Explain two actual integrations and where secrets are stored.]

## 8. Model/prompt design

[Actual provider/model, prompt versions, structured output validation, untrusted
content boundary, citations, call budgets, local/hosted/fixture distinctions.]

## 9. Deployment and operations

[Clean-start commands, dependencies, environment, redacted config, storage durability,
logging/tracing, monitoring, cost limits and failure diagnosis.]

## 10. Validation evidence

[Test strategy, scenario mapping, measured outcomes and links to evidence files.]

## 11. Cost and alternatives

[Actual spend, usage, recurring benchmark, alternatives considered and measured
quality/latency trade-offs. Disclose hardware and credit assumptions.]

## 12. Limitations

[Unimplemented guarantees, simplified business model, risks and next steps.]
