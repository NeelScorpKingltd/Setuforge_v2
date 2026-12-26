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
allocations, validation results, approvals, notifications and usage. Live
operational reads go through `SupabaseOperationsRepository`, which keeps a
per-request `contextvars.ContextVar` cache opened by FastAPI HTTP middleware
(`api.py`). Repeated table reads within one request reuse that cache to stay
fast, while every new request sees fresh Postgres updates immediately (and calls
outside a request always read live).

See `docs/ERD_AND_STAR_SCHEMA.md` for the full source ERD, PK/FK catalog,
read-only reporting views (`002_overview_views.sql`), and recommended analytics
star schema.

## 3. Calculation boundary

`setuforge_app.rules` owns normalized unit pricing, landed cost,
`import_date`-gated tariff applicability (`effective_tariff_rate`), the true
pre-disruption `REGULAR`-offer baseline (`pre_disruption_baseline_cost`), and
plan validation. The module does not call the LLM. Missing FX, stale data,
invalid capacity or an authority breach produces a blocked or escalated result.
During multi-SKU planning, `CandidatePlanner.propose()` decrements shared
supplier spare capacity across components to prevent cross-component
over-allocation. Supplier capacity older than 7 calendar days
(`is_capacity_current()`) is skipped during planning and blocked during
validation, `CandidatePlanner.validate()` checks per-component arrival
deadlines when supplied, and non-INR FX lookups (`resolve_fx_rate()`) require
`valid_on == snapshot_date` with no silent `1.0` fallback. For the MVP,
`ADMIN` users manage authorized rates through `GET`/`POST /admin/fx-rates` and
the Admin Panel (taking effect on the next request). For production, add a
daily scheduled job (e.g., `scripts/sync_fx_rates.py` via cron or `pg_cron`) to
load official reference rates stamped with `valid_on = today`, while keeping the
strict date check so a missed feed fails closed (`fx_missing: true`). See
`docs/COSTING_AND_CALCULATIONS.md` for all formulas and the worked `EVT001`
walkthrough.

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

Provider keys remain server-side. Public self-service signup is disabled in
the workspace UI; user creation and role assignment (`ADMIN`, `ANALYST`,
`APPROVER`, and `VIEWER`) are restricted to `ADMIN`-only backend endpoints
(`GET /admin/users`, `POST /admin/users`, and `PUT /admin/users/{user_id}/role`)
backed by the Supabase Auth Admin API writing to `app_metadata.role` via the
server-side `service_role`/secret key. Administrators cannot remove their own
`ADMIN` role. Supabase Auth public signups should also be disabled in the
deployed project's dashboard settings. Supabase Auth verifies bearer tokens and
backend dependencies derive ADMIN, ANALYST, APPROVER and VIEWER roles from
server-side metadata. ADMIN may cross protected role boundaries, while business
validation still applies. Approval is protected by an APPROVER dependency; the assistant and
workflow remain read-only until the approval endpoint is called. Multi-tier
executive escalation allows **only `ADMIN`** (never `APPROVER`) to override an
extra-cost authority breach via `override_authority: true` with a mandatory
≥10-character justification note (`[EXECUTIVE AUTHORITY OVERRIDE]`), while all
other hard rules remain strictly non-overridable.

Database hardening (`codebase/migrations/006_pilot_hardening.sql`, synced into
`001_runtime.sql`) enables **Row Level Security (RLS)** on all 38 `public`
tables (default-deny for direct `anon`/`authenticated` PostgREST access; the
FastAPI backend uses `service_role`), switches all 3 reporting views
(`v_available_inventory`, `v_open_component_demand`,
`v_supplier_historical_reliability`) to `security_invoker = true`, pins
`SET search_path = public` on `persist_plan` and `approve_plan`, and revokes
`EXECUTE` on both RPCs from `PUBLIC`/`anon`/`authenticated` (`service_role`
only).

## 6. RAG, Semantic Tool-Calling Assistant, and evidence boundary

The Investigate Agent uses **read-only Semantic Tool Calling**
(`setuforge_app.assistant_tools`) for structured operational facts and Pinecone
(falling back to stop-word-filtered local lexical search in `setuforge_app.rag`,
excluding `README.md`) for unstructured evidence such as operating rules,
tariff notices, qualification notes, and supplier messages. Each retrieved
passage carries a document ID, issued date, source type, and trust scope. RAG
and supplier text are explanatory context only; they cannot override structured
records or trigger a write.

### 6.1 Assistant runtime flow (`O(1)` prompt size)

1. **Matched-only entity pre-resolver:** `extract_matched_entities(question)`
   scans *only* the user's question against `plants`, `suppliers`, `components`,
   and `disruptions` and injects at most 6 matched summaries (e.g.,
   `PL01 = Pune Assembly (Pune, 3d lead)`). Unmentioned master rows are never
   injected, keeping prompt size constant regardless of catalog scale.
2. **Bounded tool planner (`OpenChatClient.plan_tool_calls`):** The LLM sees
   only 8 compact JSON tool signatures (~450 tokens total) and selects up to 4
   read-only calls using natural names or IDs (`plant="Pune"` or `"PL01"`,
   `component="Control MCU"` or `"C01"`). If no key is configured or tool
   planning fails, `fallback_tool_calls()` routes deterministically.
3. **Deterministic executor (`AssistantToolExecutor`):** Runs only allowlisted
   tools covering orders (`sales_orders`, `sales_order_lines`, `bom`,
   `customers`), inventory/inbound, `ImpactCalculator`, supplier offers
   (`effective_tariff_rate` + `landed_cost_per_piece`), supplier reliability
   (`v_supplier_historical_reliability` + untrusted messages), plans/approvals
   (`pre_disruption_baseline_cost`), network overview (`build_overview_payload`),
   and document search. Responses return totals plus capped rows (max 25).
4. **Grounded synthesis & memory:** `POST /assistant/query` forwards up to the
   last 6 turns from `assistant_messages` (trimming older assistant replies),
   synthesizes a cited answer via `complete_with_usage()`, and logs combined
   planner + synthesizer `input_tokens`, `output_tokens`, `latency_ms`, and
   `estimated_cost_inr` into `assistant_usage`.

### 6.2 Why Semantic Tool Calling was chosen over SQL generation

| Criterion | Pruned-Schema Text-to-SQL | Semantic Tool Calling (Chosen) |
| --- | --- | --- |
| **Prompt payload** | Selected table DDLs + FK hints + business rules (~600–1,200+ tokens) | 8 compact tool signatures (~450 tokens, `O(1)`) |
| **SQL & join risk** | LLM writes joins at runtime — vulnerable to 5× BOM revenue fan-out (`sales_order_lines × bom`) and forgotten rules (`on_hand - reserved - quarantine`, `import_date >= effective_from`) | Zero raw SQL generated; Python reuses `ImpactCalculator`, `rules.py`, and `overview.py` directly |
| **Number consistency** | Can drift from dashboard/approval KPIs | Guaranteed identical to Overview, Incident Room, and Approval Queue |
| **Security surface** | Requires a read-only SQL execution RPC + AST sanitizer | Strictly allowlisted, read-only Supabase REST reads |

### 6.3 Scaling blueprint for real enterprise (100–500+ warehouse tables)

If SetuForge later expands into an enterprise analytics warehouse where
pre-built tools cannot cover every ad-hoc question, adopt a **hybrid router**
rather than replacing semantic tools with unrestricted Text-to-SQL:

1. **Intent & governance router:** Keep all regulated operational KPIs,
   costing, tariffs, and approval queries on **Semantic Tools / Semantic Layer**
   (e.g., MetricFlow / Cube) as the single source of truth.
2. **Schema & glossary RAG for exploratory BI:** Index table metadata, column
   descriptions, join keys, and business definitions in a vector store; retrieve
   only the top matching tables/metrics at runtime (never dump full DDL).
3. **Guarded Text-to-SQL subgraph:** Inside LangGraph: (a) generate SQL against
   the pruned schema, (b) validate AST with `sqlglot` (strictly `SELECT`-only,
   reject DDL/DML, enforce `LIMIT`, inject tenant/plant RLS predicates from JWT),
   (c) run an `EXPLAIN` dry-run check, and (d) cap self-correction retries at
   2–3 attempts feeding DB errors back to the generator.
4. **Least-privilege DB role & HITL:** Bind the exploratory SQL runner to a
   read-only DB role restricted to approved schemas/views (zero PII/write
   grants), and trigger a human-in-the-loop approval checkpoint before executing
   expensive warehouse scans or broad exports.

## 7. Workflow and concurrency

The incident lifecycle state machine is:

`OPEN -> INVESTIGATED -> PENDING_APPROVAL -> PLAN_APPROVED -> RESOLVED`

And the plan lifecycle state machine is:

`PROPOSED / VALIDATED -> PENDING_APPROVAL -> APPROVED / REJECTED / REPLAN_REQUESTED / SUPERSEDED -> COMMITTED -> NOTIFICATION_PENDING/SENT/FAILED`

Read-only `GET /incidents` returns additive `status` and `approved_plan_id`
fields. Read-only `GET /incidents/{incident_id}/plans` exposes persisted plan
versions (always including the latest `APPROVED` plan even if newer drafts push
it past `limit`), `incident_status`, `approved_plan`, live hydrated `impact`,
`notification_summary`, and offer-enriched allocations/true-baseline cost deltas
so `APPROVER`/`ADMIN` users can review saved or committed plans without
re-running the workflow. Any incident workflow producing non-empty allocations
routes to `HUMAN_REQUIRED` (never `AUTO_COMPLETE`), and each alternative
candidate plan persists its own independent `validation` result.
`POST /plans/{plan_id}/submit` lets `ANALYST`/`APPROVER`/`ADMIN` explicitly
promote a chosen plan with rationale into `PENDING_APPROVAL` and advances an
`OPEN`/`INVESTIGATED` incident to `PENDING_APPROVAL`;
`GET /approvals/queue` (`setuforge_app.approvals`) hydrates pending, draft, and
decided requests across *all* incidents with live revenue protected, shortfall,
cutoff, extra-cost delta, and pre-commit guardrails;
`POST /plans/{plan_id}/replan` records approver feedback as
`REPLAN_REQUESTED`. In the queue summary, `revenue_protected_inr`,
`approved_count`, `protected_orders`, and `protected_critical_orders` aggregate
deduplicated (per `incident_id`) committed protection across `APPROVED` plans,
while `pending_revenue_inr`, `pending_orders`, and `pending_critical_orders`
(plus legacy aliases `exposed_orders` and `critical_orders`) track pending
exposure separately.

Migration `codebase/migrations/003_fix_approve_plan_rpc.sql` (synced into
`001_runtime.sql`) casts `so.valid_until::date` and scopes `approve_plan`'s
supplier-capacity check to committed `reservations` (excluding `p_plan_id`) plus
`p_plan_id` allocations rather than all historical drafts. Migration
`codebase/migrations/004_approval_queue.sql` (also synced into
`001_runtime.sql`) adds strategy, submission, and decision-note columns on
`plans` and updates `persist_plan` / `approve_plan` RPCs accordingly (including
accepting `PENDING_APPROVAL`). Migration
`codebase/migrations/005_incident_lifecycle.sql` (also synced into
`001_runtime.sql`) updates `approve_plan` to reject double-approval on the same
incident (`409 Conflict` in the API), mark sibling `PENDING_APPROVAL` plans as
`SUPERSEDED`, and atomically transition `incidents.status` to `PLAN_APPROVED`
(never overwriting `RESOLVED`), with an idempotent backfill for already-approved
incidents. Migration `codebase/migrations/006_pilot_hardening.sql` (also synced
into `001_runtime.sql`) adds deterministic `SELECT ... FOR UPDATE` row locking
(`plans` → `incidents` → `supplier_capacity`) inside `approve_plan` to eliminate
concurrent approval races, adds the `ADMIN`-only `p_allow_authority_override`
parameter, and applies full RLS / `security_invoker` / `search_path` /
`REVOKE EXECUTE` hardening. Migration
`codebase/migrations/007_commit_revalidation.sql` (also synced into
`001_runtime.sql`) adds nullable `plans.inventory_snapshot` and makes
`approve_plan` re-check the live authority cap (`business_settings`), MOQ and
order multiples, capacity date windows and 7-day freshness, and live usable
inventory before writing reservations; rejections return HTTP `409`.
`CandidatePlanner.propose()` matches offer arrivals
against per-`(plant_id, component_id)` deadlines from
`ImpactResult.component_deadlines` (falling back to global `min(deadlines)`). Both `/incidents/{incident_id}/plans` and `POST /workflow/run` attach
additive `network_context` metadata (supplier, component, and plant display
names, origin country, and historical OTD) and `authority_limit_inr` for the
Incident Room's 4-stage SVG supply-flow map; candidate allocations also include
`mode`, `import_date`, and `tariff_rate` for per-edge risk coloring.

Read-only and low-risk results can end at `AUTO_COMPLETE`. Any reservation or
commitment notification enters `PENDING_APPROVAL`. Approval must revalidate the
plan version and current stock/capacity before an atomic reservation. Approval
and notification are separate transactions. An idempotency key prevents
duplicate approvals and duplicate sends.

### Notification outbox & delivery

- **Queueing on approval:** When a plan is approved (`POST /plans/{plan_id}/approve`),
  the API adds `PENDING` rows to `public.notifications` only for recipients listed in
  `ALLOWED_NOTIFICATION_RECIPIENTS` (`idempotency_key = plan_id:recipient`). Sending
  happens in a separate step, so a delivery error never undoes an approval.
- **Processing the queue:** `NotificationWorker` reads due rows (`PENDING` or
  `RETRY` where `next_attempt_at <= now`) through `SupabaseRepository`
  (`pending_notifications`, `mark_notification_sent`/`mark_notification_accepted`,
  `mark_notification_delivered`, `mark_notification_acknowledged`,
  `mark_notification_retry`, and `mark_notification_failed`), updating
  `updated_at` and lifecycle timestamps on every status change.
- **Distinct delivery states (`008_notification_states.sql`):**
  `PENDING` → `RETRY` → `ACCEPTED` *(provider API accepted; delivery/read
  unconfirmed)* → `DELIVERED` → `ACKNOWLEDGED`, or `FAILED`. Delivery and
  acknowledgement can be recorded via `POST /notifications/{id}/status`
  (`APPROVER` / `ADMIN`).
- **Safety guards:** `.test` placeholder recipients are blocked before queueing
  and sending (`is_placeholder_recipient()`). Webhook deliveries sign the JSON
  payload with `Authorization: Bearer` and `X-SetuForge-Signature: sha256=...`
  when `NOTIFICATION_WEBHOOK_SECRET` is configured. `OpenChatClient` enforces
  `MAX_LLM_CALLS` (default `100`) and `MAX_DEMO_SPEND_INR` (default `500`),
  falling back to deterministic evidence when reached.
- **How it runs:** Delivery can be triggered on demand via
  `POST /notifications/process` (`APPROVER` / `ADMIN`, wired to the **Send Telegram**
  button in the UI) or by running `scripts/notification_worker.py` (`--once` or
  polling every `--interval` seconds).
- **Providers & retries:** `NOTIFICATION_PROVIDER=telegram` uses
  `TelegramNotificationSender` (`TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`); any other
  value uses `WebhookNotificationSender` (`NOTIFICATION_WEBHOOK_URL`). Failed sends
  wait `2^(attempts-1)` seconds and retry up to `max_attempts=3` before moving to
  `FAILED`.
- **Bounded supplier-read client (`setuforge_app.supplier_client`):**
  `SupplierReadClient` is a strictly read-only (`GET` only) adapter compatible
  with `project_reference/scripts/mock_supplier_api.py`. It retries only HTTP
  `429`/`502`/`503`/`504` and transport errors up to `SUPPLIER_READ_MAX_ATTEMPTS`
  (default `3`), honours clamped `Retry-After`, logs every attempt, and never
  retries `400`/`401`/`403`/`404`.

## 8. Observability and cost

The runtime migration includes `assistant_usage`, plans, validations,
approvals, reservations and notifications. `GET /health` exposes non-secret
runtime readiness flags (`supabase_configured`, `llm_configured`, `llm_model`)
that drive live frontend connectivity badges (API, LLM, and Supabase), backed by
mtime-based live `.env` LLM settings reload (`config.py`
`env_file_signature()` + in-place `_refresh_llm_settings()` in `api.py`) so
`.env` edits apply without restarting `uvicorn`. `setuforge_app.overview` computes the
read-only Overview control-room payload attached to `GET /dashboard` (KPIs,
active incidents, milestone timeline, multi-plant shortfalls, impacted/recovery
suppliers, stock health, governance counts, and supplier signals), backed by the
`security_invoker` reporting view `v_supplier_historical_reliability`
(`codebase/migrations/002_overview_views.sql`). `setuforge_app.live_data` powers
the read-only `GET /live-data` endpoint backing the tabbed **Live Data Explorer**
(all rows across all 3 plants with usable stock, deduplicated order revenue,
`import_date`-gated tariff badges/landed INR/pc, supplier remaining capacity vs.
committed reservations, and disruption lifecycle status). `propose_agent`
records LLM ranking usage (`input_tokens`, `output_tokens`, `cached_tokens`,
`latency_ms`, `estimated_cost_inr`) and surfaces it in `POST /workflow/run`.
Verified 20/20 scenario results, redacted traces (`evidence/trace.jsonl`),
live Supabase approval/restart & Telegram `ACCEPTED` receipts, and 50 measured
OpenAI `gpt-4o-mini` benchmark runs (`evidence/model_usage.csv`,
`evidence/tool_cost_ledger.csv`, `evidence/COST_ASSUMPTIONS.md`) are stored
under `evidence/`. Dashboard queries read from reporting views and never mutate
operational state.

## 9. Deployment

Install with `uv sync --extra dev` (or `pip install -e .`), configure root
`.env` (listed in `.gitignore`), and apply Supabase migrations in order:

1. `codebase/migrations/000_source_schema.sql` (base operational tables and source views)
2. `codebase/migrations/001_runtime.sql` (runtime tables and RPCs, synced with `003`–`008`)
3. `codebase/migrations/002_overview_views.sql` (`v_supplier_historical_reliability` reporting view)

When upgrading an older database that was migrated before those fixes, also
apply `codebase/migrations/003_fix_approve_plan_rpc.sql`,
`codebase/migrations/004_approval_queue.sql`,
`codebase/migrations/005_incident_lifecycle.sql`,
`codebase/migrations/006_pilot_hardening.sql`, and
`codebase/migrations/007_commit_revalidation.sql`, and
`codebase/migrations/008_notification_states.sql`. Start the server with
`uv run uvicorn setuforge_app.api:app --app-dir codebase --reload` (or
`uvicorn setuforge_app.api:app --app-dir codebase`).

## 10. Known limitations

- All 20 scenarios (`SC01`–`SC20`) pass across `run_scenarios.py` (isolated
  SQLite copies) and `run_runtime_harness.py` (real `mock_supplier_api.py`
  subprocess for `SC13`, live LLM for `SC15`/`SC20`, live Supabase Postgres for
  `SC16`/`SC17`).
- Telegram `ACCEPTED` confirms the Bot API accepted `sendMessage`, not that a
  recipient read or acknowledged it (`DELIVERED` and `ACKNOWLEDGED` are tracked
  as separate states via `POST /notifications/{id}/status`).
- Live FX feeds are not automated yet: `ADMIN` manages authorized rates via
  `GET`/`POST /admin/fx-rates`, and a daily scheduled sync is documented for
  production.
- Free-tier Supabase projects pause after 7 days of inactivity; upgrade to Pro
  for always-on production workloads.
