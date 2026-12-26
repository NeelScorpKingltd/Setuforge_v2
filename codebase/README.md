# SetuForge codebase

This is the intentionally small MVP scaffold for the SetuForge Electronics
decision workspace.

## Setup with uv (preferred)

If `uv` is installed:

```powershell
uv venv
uv sync
Copy-Item .env.example .env
uv run uvicorn setuforge_app.api:app --app-dir codebase --reload
```

The same setup can be run with `powershell -ExecutionPolicy Bypass -File
scripts/setup.ps1`. The script never creates real provider credentials.

## Setup with standard Python

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
Copy-Item .env.example .env
```

Prepare the copied source schema and data from the repository root with:

```powershell
python scripts/supabase_bootstrap.py --emit-schema
python scripts/supabase_bootstrap.py --ingest --dry-run
```

Review `output/supabase/000_source_schema.sql` in Supabase's SQL editor, run it,
then ingest the CSV rows with:

```powershell
python scripts/supabase_bootstrap.py --ingest
```

Finally run `codebase/migrations/001_runtime.sql` for application-owned state,
`codebase/migrations/002_overview_views.sql` for the read-only Overview
reporting view (`v_supplier_historical_reliability`),
`codebase/migrations/004_approval_queue.sql` for the multi-incident Approver
Workbench (`strategy`, submission/decision notes, `PENDING_APPROVAL`), and
`codebase/migrations/005_incident_lifecycle.sql` for incident lifecycle wiring
(`PLAN_APPROVED`, `SUPERSEDED`, and single-approval guard), and
`codebase/migrations/006_pilot_hardening.sql` for `SELECT ... FOR UPDATE`
row locking, `ADMIN`-only executive authority override, RLS on all `public`
tables, `security_invoker = true` views, fixed `search_path`, and `REVOKE
EXECUTE` RPC hardening, and `codebase/migrations/007_commit_revalidation.sql`
for commit-time authority, inventory, MOQ/order-multiple, and capacity
window/freshness rechecks in `approve_plan`, and
`codebase/migrations/008_notification_states.sql` for distinct `ACCEPTED`,
`DELIVERED`, and `ACKNOWLEDGED` alert timestamps. If upgrading an
existing database initialized from an older `001_runtime.sql`, also apply
`codebase/migrations/003_fix_approve_plan_rpc.sql`.
Do not modify the supplied SQLite snapshot. Use the service-role key only on the
server or in a protected local setup; never expose it in the frontend.

Start the API:

```powershell
uvicorn setuforge_app.api:app --app-dir codebase --reload
```

The API exposes `GET /health`, `POST /assistant/query`,
`GET /incidents/{incident_id}/plans`, `GET /approvals/queue`,
`POST /workflow/run?incident_id=EVT001`, `POST /plans/{plan_id}/submit`,
`POST /plans/{plan_id}/replan`, and the approver-only
`POST /plans/{plan_id}/approve`, `GET/POST /admin/fx-rates`, and
`POST /notifications/{id}/status`. The frontend in
`codebase/frontend/index.html` is the live operations workspace covering
**Overview**, **Incident Room** (with 4-stage SVG supply-flow map), **Approver
Workbench**, **Live Data Explorer**, **Assistant**, and **Admin Panel**.

### Migrations (apply in order)

1. `codebase/migrations/000_source_schema.sql`
2. `codebase/migrations/001_runtime.sql` (synced with `003`–`008`)
3. `codebase/migrations/002_overview_views.sql`
4. Upgrades for older DBs: `003_fix_approve_plan_rpc.sql`, `004_approval_queue.sql`,
   `005_incident_lifecycle.sql`, `006_pilot_hardening.sql`,
   `007_commit_revalidation.sql`, `008_notification_states.sql`

### Evidence & benchmark commands

```powershell
.venv\Scripts\python.exe scripts\run_scenarios.py
.venv\Scripts\python.exe scripts\run_runtime_harness.py
.venv\Scripts\python.exe scripts\build_evidence.py
.venv\Scripts\python.exe scripts\record_live_e2e_proof.py
.venv\Scripts\python.exe scripts\run_benchmark.py
```

## Configuration

`OPENCHAT_API_BASE_URL` must point to an OpenAI-compatible endpoint. For
OpenAI, use `https://api.openai.com/v1` and set `OPENCHAT_MODEL=gpt-4o-mini`.
The application calls `/chat/completions` and sends the model name from
`OPENCHAT_MODEL`. Keep all provider keys server-side.

Supabase is used for Postgres and authenticated application state. Pinecone is
used for document/evidence retrieval. The LangGraph workflow contains four
agent nodes: Investigate, Impact, Propose, and Validate/Risk. The LLM receives
retrieved evidence and cannot call approval, reservation or notification tools.

### Document ingestion and RAG

Create a Pinecone index with dimension `256`, configure the Pinecone settings,
and place new `.txt`/`.md` files in `rag/input`. Run
`python scripts/ingest_documents.py`. Successful files are upserted in batches
and moved to `rag/archive`; failed or unconfigured uploads remain in `rag/input`
for retry. The Investigate Agent searches both folders locally when Pinecone is
not configured.

## Tests

```powershell
pytest codebase/tests
```

## Boundaries

- `setuforge_app.rules` owns deterministic cost and validation rules.
- `setuforge_app.overview` owns deterministic, read-only Overview KPI, multi-plant
  shortfall, impacted-supplier, and governance aggregation for `GET /dashboard`.
- `setuforge_app.live_data` owns the full-coverage, read-only enriched dataset
  payload for the tabbed Live Data Explorer (`GET /live-data`).
- `setuforge_app.approvals` owns cross-incident approval-queue hydration,
  real impact/extra-cost metrics, and pre-commit guardrails for `GET /approvals/queue`.
- `setuforge_app.assistant_tools` owns the 8 read-only semantic tools,
  bidirectional ID/name resolution, matched-only entity pre-resolution, and
  deterministic fallback router for the operations assistant.
- `setuforge_app.graph` owns LangGraph read-only orchestration.
- `setuforge_app.llm` owns OpenChat connectivity.
- `setuforge_app.repositories` owns Supabase/Pinecone adapters.
  `SupabaseOperationsRepository` caches table reads per request using
  `contextvars.ContextVar` (cleared when each request ends), so live Supabase
  Postgres edits show up on the next request without restarting the server.
- Approval and reservation writes use Supabase transaction functions with
  version/idempotency guards. Approved plans queue notification rows only for
  recipients in `ALLOWED_NOTIFICATION_RECIPIENTS`. Set `NOTIFICATION_PROVIDER`
  (`telegram` with `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID`, or a webhook via
  `NOTIFICATION_WEBHOOK_URL`) in `.env` to send live messages. Queued rows are
  processed on demand by `POST /notifications/process` (**Send Telegram** button
  for `APPROVER`/`ADMIN`) or continuously by `scripts/notification_worker.py`
  with automatic retries.
- Apply `codebase/migrations/001_runtime.sql` before using live persistence.
