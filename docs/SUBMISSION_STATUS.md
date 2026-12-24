# Submission status

The implementation currently includes four LangGraph agents, deterministic
impact/planning/validation, Supabase runtime migrations, Pinecone Documents API
RAG, Telegram notification delivery, a retry worker, an Admin authority setting,
and a 20-scenario runner.

Verified locally: 17 tests pass; 20 scenarios execute, with 12 static cases and
8 explicitly marked `PARTIAL_RUNTIME`. SC01 now demonstrates a valid plan when
incremental cost is within authority; SC14 demonstrates the authority block.

Generated submission report: `output/pdf/approach_and_results.pdf` (9 pages).

Live and runtime evidence completed:

- Supabase runtime tables/grants were applied and the authority setting was
  seeded. See `evidence/live_integration_receipts/supabase_runtime_migration.json`.
- Supabase persistence was verified with completed workflow rows and proposed
  plans; no approval was fabricated because the sampled project had no committed
  approval. See `supabase_persistence_approval.json`.
- OpenAI-compatible `gpt-4o-mini` completed successfully with token, latency and
  estimated cost metadata in `openchat_test.json`.
- Pinecone returned three evidence matches in the configured namespace and
  Telegram accepted the test notification; both receipts are redacted.
- The runtime harness now covers provider retry, duplicate/concurrent
  idempotency, stale-version rejection, migration guards and role boundaries.

The final ZIP is assembled from the source, report, scenario outputs and
redacted evidence; populated `.env` files and provider secrets are excluded.
