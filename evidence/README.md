# Evidence Directory

Redacted outputs and measured receipts from SetuForge scenario runs, live provider proofs, and the 10-investigation + 20-question benchmark. No API keys, bot tokens, JWTs, or raw chat IDs are stored here.

- `scenario_results.csv`: Official 8-column expected-vs-actual matrix for `SC01`–`SC20` (`20/20 PASS`).
- `trace.jsonl`: Structured, redacted trace events covering `SC01`–`SC20` (including `SC13` 429→200 retry attempts, `SC15` prompt-injection check, `SC16`/`SC17` live Postgres concurrency/revalidation, `SC18` 503→503→`ACCEPTED`, and `SC20` `VIEWER` refusal).
- `model_usage.csv`: Official 16-column ledger with 50 real measured `gpt-4o-mini` runs (10 investigations + 20 primary questions + 20 alternative-A questions).
- `tool_cost_ledger.csv`: Official 17-column cost ledger with dated pricing URLs, account-wide free tiers, and 30-day projection (`100` investigations / `500` questions / `100` approved plans).
- `COST_ASSUMPTIONS.md`: Pricing sources, FX rate, mean/p95 latencies, Primary vs. Alternative A measured trade-off, and budget ceiling compliance.
- `demo.md`: Timed 7-minute demonstration script.
- `live_integration_receipts/`: Redacted receipts for Supabase migrations (`000`–`008`), live approval + restart persistence, Pinecone Documents API, OpenAI/OpenChat benchmark summary, and Telegram worker `ACCEPTED` dispatch.
