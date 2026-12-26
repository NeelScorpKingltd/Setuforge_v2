# Cost Assumptions & Measured Benchmark Summary

**Checked on:** 2026-12-26
**USD → INR FX rate used:** `1 USD = ₹84.00` (budget planning reference)
**Demo spend ceiling:** `₹500.00` (`MAX_DEMO_SPEND_INR=500`, `MAX_LLM_CALLS=100` in runtime defaults)

## 1. Official Pricing Sources

| Service | Plan | Rate / Free Allowance | Source |
| --- | --- | --- | --- |
| OpenAI (`gpt-4o-mini`) | Pay-as-you-go | `$0.15 / 1M` input tokens (`₹12.60/1M`), `$0.60 / 1M` output tokens (`₹50.40/1M`) | https://openai.com/api/pricing |
| Supabase | Free | 500 MB Postgres, 5 GB egress, 50k MAU (pauses after 7 days idle) | https://supabase.com/pricing |
| Pinecone | Starter | 2 GB storage, 1M RU/mo, 2M WU/mo | https://www.pinecone.io/pricing |
| Telegram Bot API | Free | 30 msg/s global, 1 msg/s per chat | https://core.telegram.org/bots/api |

## 2. Measured Sample Results (50 Live LLM Runs in `evidence/model_usage.csv`)

| Workload | Runs | Input tokens | Output tokens | Mean latency | p95 latency | Total cost (INR) | Mean cost/run (INR) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Incident investigations (6 live + 4 isolated) | 10 | 2,197 | 454 | 14095 ms | 26227 ms | ₹0.0506 | ₹0.0051 |
| Assistant questions — **Primary** (2-call `gpt-4o-mini`) | 20 | 48,486 | 4,860 | 10208 ms | 17673 ms | ₹0.8559 | ₹0.0428 |
| Assistant questions — **Alternative A** (1-call det. router + synth) | 20 | 19,302 | 3,660 | 6892 ms | 13791 ms | ₹0.4277 | ₹0.0214 |
| **Total benchmark sample** | **50** | **69,985** | **8,974** | — | — | **₹1.3341** | — |

## 3. Measured Alternative Trade-Off (Same 20 Questions)

| Metric | Primary (2-call LLM planner + synth) | Alternative A (1-call det. router + synth) | Delta (Alt A vs Primary) |
| --- | ---: | ---: | ---: |
| Total tokens | 53,346 | 22,962 | -30,384 (-57.0%) |
| Mean latency | 10208 ms | 6892 ms | -3316 ms |
| Total cost (INR) | ₹0.8559 | ₹0.4277 | ₹-0.4282 |
| Evidence source parity | 100.0% | 80.0% | 16/20 overlapping evidence IDs |

**Takeaway:** Alternative A cuts token usage and round-trip latency significantly by removing the planner LLM call. We keep **Primary** as default for flexible natural-language multi-turn phrasing, and keep Alternative A (`fallback_tool_calls()`) active as the automatic zero-cost fallback whenever the LLM planner fails or hits budget caps.

## 4. 30-Day Production Projection (`100 investigations + 500 questions + 100 approved notifications`)

- **LLM spend (Primary, incl. +10% retry buffer):** `₹24.09 / month`
- **LLM spend (Alternative A, incl. +10% retry buffer):** `₹12.32 / month`
- **Supabase (Free tier, account-wide once):** `₹0.00 / month` *(upgrade to Pro `$25/mo` ≈ `₹2,100/mo` for always-on production without 7-day auto-pause)*
- **Pinecone (Starter, account-wide once):** `₹0.00 / month` *(~600 queries <1% of 1M RU allowance)*
- **Telegram Bot API (Free, ~220 alerts incl. +10% retry buffer):** `₹0.00 / month`
- **Estimated recurring cloud cash total (Primary):** **`₹24.09 / month`** (well within the `₹500.00` dev ceiling; demo sample cost was `₹1.3341`, **0.27%** of ceiling).

## 5. Exclusions

- Developer workstation hardware, electricity, and internet connectivity.
- Human approver / operations review labor time.
- Failed-attempt provider cost on timeouts beyond the +10% modeled retry buffer.
