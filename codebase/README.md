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

Finally run `codebase/migrations/001_runtime.sql` for application-owned state.
Do not modify the supplied SQLite snapshot. Use the service-role key only on the
server or in a protected local setup; never expose it in the frontend.

Start the API:

```powershell
uvicorn setuforge_app.api:app --app-dir codebase --reload
```

The API exposes `GET /health`, `POST /assistant/query`,
`POST /workflow/run?incident_id=EVT001`, and the approver-only
`POST /plans/{plan_id}/approve`. The frontend in
`codebase/frontend/index.html` is a static glass-style workspace mockup; serve
it from the same host or a configured frontend host.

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
- `setuforge_app.graph` owns LangGraph read-only orchestration.
- `setuforge_app.llm` owns OpenChat connectivity.
- `setuforge_app.repositories` owns Supabase/Pinecone adapters.
- Approval and reservation writes use Supabase transaction functions with
  version/idempotency guards. Approved plans enqueue allowlisted notification
  rows; `scripts/notification_worker.py` retries delivery with bounded backoff.
- Apply `codebase/migrations/001_runtime.sql` before using live persistence.
