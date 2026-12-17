# SetuForge Electronics

SetuForge is an evidence-grounded supply-chain recovery workspace. Deterministic
software owns stock counts, transactions, costs, capacity and rules; the LLM
handles natural-language retrieval and explanation behind strict validation and
human approval.

## Project documents

- [Product requirements](product.md)
- [Implemented architecture](architecture.md)
- [ERD and star-schema recommendation](docs/ERD_AND_STAR_SCHEMA.md)
- [High-level flow and ERD PDF](output/pdf/setuforge_high_level_flow_and_erd.pdf)
- [Runnable codebase README](codebase/README.md)

## Quick start

Preferred with uv:

```powershell
uv venv
uv sync
Copy-Item .env.example .env
uv run uvicorn setuforge_app.api:app --app-dir codebase --reload
```

Fallback with standard Python:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e .
Copy-Item .env.example .env
uvicorn setuforge_app.api:app --app-dir codebase --reload
```

The self-contained source snapshot is now under `data/`, `documents/`, and
`scenarios/`. The governing brief and submission references are under
`project_reference/`. Load the supplied source schema/data first, then apply
`codebase/migrations/001_runtime.sql` to Supabase.
