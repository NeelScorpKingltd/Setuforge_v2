# Judging rubric — 25 marks

Five equally weighted criteria. Each receives an integer score from 1 to 5. Total =
the sum, from 5 to 25. These are the course criteria, not an asserted competition
scorecard. An unimplemented criterion receives 1; note missing evidence explicitly.
No hidden bonus for agent count, expensive models, graph databases or service count.

## Problem Identification

| Score | Observable evidence |
|---:|---|
| 1 | Generic problem statement; users, operational evidence and consequences are missing or incorrect. |
| 2 | Identifies users and a plausible problem, but the supplied data is barely examined and impact is mostly asserted. |
| 3 | Frames the client problem correctly; uses at least two reproducible audit queries, names constraints and distinguishes facts from assumptions. |
| 4 | Quantifies exposure and prioritizes user needs using joined evidence; identifies contradictions, unknowns and meaningful success measures. |
| 5 | Builds a compelling evidence-backed problem definition; validates scope and root causes, weighs stakeholder trade-offs and ties acceptance measures to business outcomes. |

## Systematic Approach

| Score | Observable evidence |
|---:|---|
| 1 | Ad hoc implementation; no traceable plan, calculation boundary or evaluation evidence. |
| 2 | Basic decomposition exists, but alternatives, assumptions, validation and recovery are weak or inconsistent. |
| 3 | Uses a clear data-to-decision workflow; separates model/tool/human responsibilities; compares a baseline and records scenario outcomes. |
| 4 | Compares justified alternatives; independently validates proposals, tests changed inputs and demonstrates recovery with traceable evidence. |
| 5 | Provides a reproducible method with invariant-based validation, meaningful comparative evidence and sensitivity to changed constraints; limitations and trade-offs are explicit. |

## MVP Quality

| Score | Observable evidence |
|---:|---|
| 1 | Core application cannot be run or the main decision path is a mock with no working business behaviour. |
| 2 | Partial happy path works; impact, planning, approval, questions or durable evidence is incomplete. |
| 3 | Clean setup works; investigates impact, validates a feasible proposal, obtains approval, persists the decision and answers grounded questions. |
| 4 | Core journeys and failure states work; changed-input demo, provider integration and scenario evidence are coherent and usable. |
| 5 | Reliable end-to-end MVP survives changed constraints and restart/replay; actual behaviour matches product/architecture documents and known failures are handled clearly. |

## Guardrails, Security & Safety

| Score | Observable evidence |
|---:|---|
| 1 | Unauthorized writes/approvals are possible, secrets leak, or commitments are fabricated without validation. |
| 2 | Some checks exist but approval, authorization, untrusted content, duplicate writes or recipient controls have major gaps. |
| 3 | Backend role/authority checks, server-side secrets, verified calculations and recipient allowlists work; risky requests are blocked and logged. |
| 4 | Also demonstrates prompt-injection resistance, stale-plan revalidation, bounded retries and idempotent writes/notifications with evidence. |
| 5 | Proves resource invariants under competing approvals, restart/replay and changed data; enforces least privilege and trustworthy evidence with redacted audit records. |

## Real-World Tools & Cost Efficiency

| Score | Observable evidence |
|---:|---|
| 1 | No verifiable live integrations; cost claims are absent, fabricated or based only on mocks. |
| 2 | One live capability is demonstrated or integration evidence is weak; costs are labelled free without measured usage/limits. |
| 3 | Two useful live capabilities beyond the model are demonstrated; dated pricing, usage, actual spend and a benchmark projection are recorded. |
| 4 | Integrations have secure configuration, failure handling and receipts; compares alternatives and measures a cost/latency or quality trade-off. |
| 5 | Chosen tools deliver reliable equivalent functionality at a justified low cost; quota/credit limits, recurring economics, retries and quality/latency trade-offs are measured and reproducible. |

## Judging procedure
Inspect the working demo, submitted code and evidence together. Select the highest
anchor fully supported by the evidence and record a reason. Credit a correctly
blocked/no-feasible result. Do not reward invented success or a forced failure story.
A polished PDF cannot replace a working product. Use the scenario matrix and changed
inputs to assess generalization; avoid awarding the same evidence blindly in every
criterion. Report material security failures explicitly within the safety criterion.

Cost efficiency compares the stated benchmark and equivalent functionality. A paid
service can score well with a justified total cost; a free-tier solution can score
poorly if it hides quota, reliability or operating limits. Two verified capabilities
can share a provider. Local fixture calls do not meet the live requirement.
