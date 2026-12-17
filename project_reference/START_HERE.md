# SetuForge Electronics: Supply-Chain Recovery Challenge

An FDE project about evidence, feasible decisions and working integrations.

## Your assignment
A simulated tariff changes the cost of two critical components. Build an application
that identifies affected customer commitments, investigates alternatives, checks a
recovery plan, obtains authorized approval and records what actually happened.
An internal operations user must also be able to ask questions grounded in records.

Start with `SetuForge_Project_Brief.pdf`. It explains the client, problem-framing work,
MVP, scenarios, submission requirements and the 25-mark rubric.

## What is in this pack
| Location | Purpose |
|---|---|
| `SetuForge_Project_Brief.pdf` | Student assignment and assessment contract |
| `PROJECT_BRIEF.md` | Accessible/editable text version of the brief |
| `DATA_GUIDE.md` | Table relationships, scope, units, timing and source precedence |
| `data/setuforge_operations.db` | Ready-to-query SQLite snapshot; preserve the original |
| `data/csv/` | Same 24 tables as CSV, not an additional dataset |
| `data/schema.sql` / `data/schema_and_seed.sql` | Empty schema / complete SQL reconstruction |
| `data/data_dictionary.csv` | Column inventory, types, keys, meanings and units |
| `data/dataset_manifest.json` | Counts, seed, snapshot and version |
| `documents/` | 27 fictional policy/register/message documents |
| `scenarios/` | 20 independent test scenarios with overrides and runtime instructions |
| `EDGE_CASES.md` | Scenario ladder and expected behaviours |
| `TOOL_AND_COST_GUIDE.md` | Real integrations, budget evidence and cost comparison |
| `SUBMISSION_CHECKLIST.md` | Required final hand-in and demo |
| `RUBRIC.md` | Five criteria, each scored from 1 to 5 |
| `templates/` | Templates to complete, not prewritten project answers |
| `starter/contracts.py` | Optional interface boundaries, not an implemented system |
| `scripts/` | Dataset utilities and a labelled local supplier API fixture |
| `SOURCE_PROVENANCE.md` | Reference repository, pinned commit and reuse boundaries |

## First 30 minutes
Use Python 3.10 or later. The supplied data utilities use the standard library only.
Run commands from this pack's root:

```bash
python scripts/inspect_data.py
python scripts/validate_data.py
python scripts/apply_scenario.py --base data/setuforge_operations.db --scenario scenarios/SC04.json --output runtime/sc04.db
python scripts/mock_supplier_api.py --db runtime/sc04.db --port 8765 --fail-first 1
```
The last command stays running until Ctrl+C. From another terminal or your REST client:
`GET http://127.0.0.1:8765/health`,
`GET http://127.0.0.1:8765/suppliers/S02/capacity`,
`GET http://127.0.0.1:8765/offers?component_id=C01`.
The first capacity request returns a simulated 429; the next succeeds.

To reconstruct the SQL snapshot:
```bash
python -c "import sqlite3,pathlib; c=sqlite3.connect('reconstructed.db'); c.executescript(pathlib.Path('data/schema_and_seed.sql').read_text()); c.close()"
```
To regenerate inputs in a NEW directory without changing this pack:
```bash
python scripts/generate_data.py --seed 42 --output runtime/regenerated
```
The generator overwrites generated inputs in its output directory. Never point it at
an application's live runtime state. The PDF and student templates are separate
assignment materials; the generator recreates data, documents and scenario fixtures.

## Inspect the original repository files (optional)
The original synthetic fixture, tariff event and guides are linked in
`data/upstream_reference_manifest.json`. To fetch the pinned files into a separate
local directory with hash verification:
```bash
python scripts/fetch_upstream_reference.py --output runtime/upstream_reference
```
This requires internet access and does not execute the downloaded source.
See SOURCE_PROVENANCE.md before redistributing any upstream material.

## What you must implement
Your UI, API, authentication/authorization, operational tools, calculations, planner,
independent validation, durable workflow state, assistant, audit evidence, provider
adapters and meaningful tests. Framework, database and number of agents are your
choices. A graph database is optional. SQL joins can express the dependencies.

## What you submit
1. `approach_and_results.pdf`: problem identification, evidence, approach and results.
2. `product.md`: complete product requirements and final MVP behaviour.
3. `architecture.md`: the implemented architecture, data/security boundaries and trade-offs.
4. `codebase/`: the actual runnable application, dependency locks, tests and README.
5. `evidence/`: scenario results, tool traces, cost ledger and live integration receipts.

Total score: 25. A simulator is useful for tests but does not count as a live integration.
All seed contacts are deliberately non-deliverable `.test` addresses. Configure only
opted-in classmates for a live demonstration. No real procurement or payment is required.
