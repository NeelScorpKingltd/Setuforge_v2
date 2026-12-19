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
| Analyst | Investigate, retrieve evidence, propose plans | Approve, reserve, send commitment |
| Approver | Review and approve/reject within authority | Approve over authority or stale plan |
| Viewer | Read dashboards and ask questions | Any write, approval or notification |
| Administrator | Manage access and provider configuration; operate protected role boundaries | Bypass business validation |

## 3. MVP goals

- Identify the affected orders, components and shortages.
- Produce a traceable candidate plan.
- Independently validate cost, capacity, qualification, timing, units and authority.
- Persist proposal, validation and approval state.
- Answer grounded operations questions with evidence IDs.
- Track tool/model usage and notification status.
- Complete low-risk/read-only flows automatically and escalate only critical or
  commitment decisions.

## 4. User journeys

1. User or event starts the declarative workflow.
2. Investigate Agent retrieves structured and document evidence.
3. Impact Agent calculates demand, deadlines, usable supply and shortfall.
4. Propose Agent creates a versioned allocation plan.
5. Validate and Risk Agent independently checks the plan and classifies the outcome.
6. Low-risk/read-only results complete automatically; commitment or critical cases escalate.
7. Authenticated approver approves or rejects an escalated plan.
8. Backend revalidates and commits exactly once.
9. Notification worker sends only to an allowlisted recipient.
10. Viewer asks read-only questions through the assistant.

## 5. Functional requirements

| ID | Requirement | Acceptance |
|---|---|---|
| FR-001 | Trace incident impact | Open orders and component demand are shown with source IDs |
| FR-002 | Calculate supply gap | Inventory and timely confirmed inbound are subtracted once |
| FR-003 | Normalize costs | Units and authorized FX are required before comparison |
| FR-004 | Validate plans | Capacity, MOQ, timing, qualification and authority are checked |
| FR-005 | Version plans | Revisions are distinguishable and stale versions cannot commit |
| FR-006 | Enforce authorization | Backend role checks protect approval and writes |
| FR-007 | Persist approval | Decision survives restart and duplicate replay |
| FR-008 | Ground assistant | Answers include evidence and decline unsupported conclusions |
| FR-009 | Track usage | Model, tool, latency and estimated cost are recorded |
| FR-010 | Handle failure | Notification failure does not roll back approval |
| FR-011 | Declarative routing | Agent status selects automatic, revise, blocked or human-escalation path |
| FR-012 | Bounded RAG | Document retrieval returns provenance and cannot trigger writes |

## 6. User-visible states

`PROPOSED` is not approved. `APPROVED` is not purchased. `COMMITTED` means the
modeled reservation was written, not that physical delivery occurred. Provider
acceptance, delivery and read/acknowledgement are separate notification states.
Low-risk/read-only flows may end automatically. `ESCALATE` means a human decision
is required before a consequential action, not that an agent failed silently.

## 7. Business rules

Use the supplied `DATA_GUIDE.md` and `documents/02_operating_rules.md` as the
authoritative calculation contract. RAG retrieves explanatory evidence, while
Supabase/Postgres supplies structured facts. The LLM cannot create prices,
capacities, quantities, approvals or missing exchange rates.

## 8. Scope and limitations

The MVP does not perform real purchase orders, payments, customs filings,
continuous transport tracking, cross-plant transfers or factory-line scheduling.
The Pinecone index is evidence retrieval, not a system of record.
