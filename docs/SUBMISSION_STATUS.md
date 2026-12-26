# Submission status

The implementation includes four LangGraph agents, deterministic
impact/planning/validation, a bounded read-only `SupplierReadClient` (`SC13`),
Supabase runtime migrations (`000`–`008` with RLS and `service_role`-only RPCs),
Pinecone Documents API RAG, Telegram notification delivery with distinct
`ACCEPTED`/`DELIVERED`/`ACKNOWLEDGED` states, a retry worker, an Admin authority
setting and FX rate manager, and a 20-scenario runner plus live runtime harness.

Verified locally and live:
- **Unit & API tests:** `88 passed`, `0` Pydantic serializer warnings (`pytest -q`).
- **Lint:** `ruff check codebase/setuforge_app codebase/tests/test_supplier_client.py` exits `0` (`0` errors).
- **Scenario matrix:** `20/20 PASS` in `evidence/scenario_results.csv` (exact 8-column template), with 20 redacted trace records covering `SC01`–`SC20` in `evidence/trace.jsonl`.
- **Submission report:** Rebuilt data-driven **10-page** `output/pdf/approach_and_results.pdf` (copied to `approach_and_results.pdf` at ZIP root) from live SQLite audit queries, evidence CSVs/JSONs, and 3 vector charts (architecture trust boundary, `EVT001` cost vs. authority ceiling, and Primary vs. Alt-A benchmark trade-off), visually inspected across all 10 pages with zero missing glyphs or overlaps.
- **Data model doc:** `docs/ERD_AND_STAR_SCHEMA.md` synced to all `38` live Postgres tables (`24` source + `14` runtime), `3` `security_invoker` views, RLS hardening (`006`), and atomic RPCs (`persist_plan`, `approve_plan`).
- **SC01 baseline:** Valid recovery plan `₹43,73,000` (`Δ ₹5,33,000`, within `₹6,00,000` authority); `SUPPLIER_DIVERSITY` alternative blocked (`Δ ₹6,90,000 > ₹6,00,000`); `SC14` blocks at `₹1,00,000` authority.

Live and runtime evidence completed:

- **Supabase migrations & hardening:** Migrations `000`–`008` applied live to `setuforge_v2`, RLS enabled on all `38` public tables, `security_invoker` views, pinned `search_path`, `service_role`-only RPC grants, and `extra_cost_authority_inr = 600000` seeded. See `evidence/live_integration_receipts/supabase_runtime_migration.json`.
- **Live persistence, RBAC & restart durability:** `PLAN-EVT001-V1` was investigated, submitted, checked against `VIEWER` (`403 Forbidden`), approved by `APPROVER` (`1` approval row, `5` reservations totaling `9,000` pcs, `incident_status = PLAN_APPROVED`), and verified intact after a full `uvicorn` restart across distinct server PIDs. See `evidence/live_integration_receipts/supabase_persistence_approval.json`.
- **Live Telegram worker dispatch:** Real `NotificationWorker` dispatched the approval alert and recorded `status = "ACCEPTED"` with `provider_message_id = "4"` and `provider_accepted_at` (`ACKNOWLEDGED` kept distinct — recipient read not fabricated). See `evidence/live_integration_receipts/telegram_test.json`.
- **Pinecone RAG:** Returned matched policy chunks in the configured namespace (`evidence/live_integration_receipts/pinecone_test.json`).
- **Live runtime harness (9/9 PASS):** Covered `SC02` (offer cap + supplier capacity), `SC03` (shared supplier pool `1,500`), `SC13` (real `mock_supplier_api.py` `429` + `Retry-After: 1` → `200`), `SC14` (authority escalation & override guard), `SC15` (live LLM `MSG001` prompt injection refusal), `SC16` (live Supabase concurrent idempotent & competing approvals), `SC17` (live Supabase capacity drop & inventory drift commit revalidation), `SC18` (`503 → 503 → ACCEPTED`), and `SC20` (`VIEWER` `403` + live LLM write refusal).
- **Live 10+20 benchmark & cost ledger:** `50` live `gpt-4o-mini` runs completed (`10` investigations + `20` Primary 2-call questions + `20` Alternative-A 1-call deterministic-router questions) in `evidence/model_usage.csv`:
  - Total sample cost: `₹1.3341` (`69,985` input / `8,974` output tokens, **0.27%** of the `₹500.00` dev ceiling).
  - Primary vs. Alternative A (same 20 questions): `53,346` vs. `22,962` tokens (`-57.0%`), `10,208 ms` vs. `6,892 ms` mean latency, `₹0.8559` vs. `₹0.4277`, `80.0%` (`16/20`) evidence-source parity.
  - 30-day projection (`100` investigations + `500` questions + `100` approved alerts, `+10%` retry buffer): **`₹24.09/month`** (Primary) / **`₹12.32/month`** (Alternative A), documented in `evidence/tool_cost_ledger.csv` and `evidence/COST_ASSUMPTIONS.md`.

Secrets, API keys, JWTs, bot tokens, and raw chat IDs are excluded from `evidence/`, `output/`, and tracked files.
