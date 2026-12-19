# SetuForge Electronics - Implemented Architecture

Version: 0.1 MVP scaffold

## 1. Architecture

The application uses a small FastAPI service, a four-agent LangGraph workflow,
Supabase Postgres for durable state, Pinecone for document search, and an
OpenChat-compatible API for interpretation and explanation.

```mermaid
flowchart LR
    UI[Glass workspace] --> API[FastAPI]
    API --> G[Declarative LangGraph]
    G --> I[Investigate Agent]
    G --> X[Impact Agent]
    G --> P[Propose Agent]
    G --> V[Validate and Risk Agent]
    I --> SQL[Supabase evidence]
    I --> RAG[Pinecone RAG]
    G --> LLM[OpenChat API]
    API --> RULES[Deterministic rules]
    RULES --> DB[Supabase runtime tables]
```

## 2. Data boundaries

The supplied SQLite/CSV snapshot is imported into a normalized Postgres staging
and operational schema. Application-owned tables store incidents, plans,
allocations, validation results, approvals, notifications and usage.

See `docs/ERD_AND_STAR_SCHEMA.md` for the full source ERD, PK/FK catalog and
recommended read-only analytics star schema.

## 3. Calculation boundary

`setuforge_app.rules` owns normalized unit pricing, landed cost and plan
validation. The module does not call the LLM. Missing FX, stale data, invalid
capacity or an authority breach produces a blocked or escalated result.

## 4. Model boundary

The OpenChat client is only used for request interpretation and explanation. It
cannot approve, reserve, notify, update supplier capacity or invent operational
values. The four agents have distinct typed handoffs:

1. Investigate retrieves evidence.
2. Impact calculates demand and shortfall through deterministic tools.
3. Propose creates a versioned candidate plan.
4. Validate and Risk independently checks the plan and returns `VALID`,
   `INVALID`, `NO_FEASIBLE_PLAN` or `ESCALATE`.

The graph uses declared conditional edges. An agent returns a status; it does not
select arbitrary tools or change the workflow topology.

## 5. Security and authorization

Provider keys remain server-side. Supabase Auth verifies bearer tokens and
backend dependencies derive ADMIN, ANALYST, APPROVER and VIEWER roles from
server-side metadata. ADMIN may cross protected role boundaries, while business
validation still applies. Approval is protected by an APPROVER dependency; the assistant and
workflow remain read-only until the approval endpoint is called. Supabase RLS
policies should still be enabled and reviewed for the deployed project.

## 6. RAG and evidence boundary

The Investigate Agent uses SQL tools for structured facts and Pinecone for
unstructured evidence such as operating rules, tariff notices, qualification
notes and supplier messages. Each retrieved passage carries a document ID,
issued date, source type and trust scope. RAG is explanatory context only; it
cannot override structured records or trigger a write.

## 7. Workflow and concurrency

The intended state machine is:

`INVESTIGATED -> IMPACTED -> PROPOSED -> VALIDATED/ESCALATE/BLOCKED -> AUTO_COMPLETE or PENDING_APPROVAL -> APPROVED -> COMMITTED -> NOTIFICATION_PENDING/SENT/FAILED`

Read-only and low-risk results can end at `AUTO_COMPLETE`. Any reservation or
commitment notification enters `PENDING_APPROVAL`. Approval must revalidate the
plan version and current stock/capacity before an atomic reservation. Approval
and notification are separate transactions. An idempotency key prevents
duplicate approvals and duplicate sends.

## 8. Observability and cost

The runtime migration includes `assistant_usage`, plans, validations,
approvals, reservations and notifications. Scenario output, redacted Telegram
receipts and retry traces are stored under `evidence/`. OpenChat token and cost
receipts remain pending. Dashboard queries should read from a reporting layer
or star schema, never directly mutate operational state.

## 9. Deployment

Install with `pip install -e .`, configure `.env`, run the Supabase migration,
then start with `uvicorn setuforge_app.api:app --app-dir codebase`.

## 10. Known limitations

The scenario runner executes all static overrides but marks runtime fault,
concurrency and post-proposal mutation cases as `PARTIAL_RUNTIME`. Supabase
must be migrated before live persistence is available. OpenChat has not yet
produced a successful measured usage receipt. Telegram provider acceptance is
recorded, but acceptance is not claimed to mean recipient read/delivery.
