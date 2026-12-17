# Real-world tools and cost discipline

## What counts
Demonstrate **two live integrations beyond the language-model call**:
1. A hosted durable data/auth service: for example a hosted PostgreSQL database
   with access control. Write an approved decision and show it persists after restart.
2. An external notification destination: opted-in classmate email, push notification,
   or a team-owned authenticated webhook. Show an actual provider receipt and the
   recipient side. A webhook must be reachable outside the local process and be
   protected against unauthorized writes.
These can come from one provider if they are distinct working capabilities. Another
pair is acceptable if it proves equivalent operational value; document the mapping.
Your core app can run locally. Hosted UI, a graph database and paid infrastructure
are not mandatory. More services do not earn more marks by themselves.

A local fixture, a printed 'sent' message, a mocked SDK response or an LLM describing
an action does not count as a live service. The bundled mock supplier API is for
repeatable integration tests only. Label fixtures and real services in the UI/logs.

## Candidates to investigate (checked 5 December 2026)
| Capability | Candidate | Investigation required |
|---|---|---|
| Hosted data/auth | Supabase | Free plan, quotas, project pause, row-level security and key exposure |
| Notifications | Firebase Cloud Messaging | No-cost messaging; client registration, HTTPS/service worker and token handling |
| Notifications | Resend | Free plan/daily limits, verified sender/domain and test-recipient restrictions |
| Webhook/hosting | Cloudflare Workers | Free plan has runtime limits; choose supported work and bound CPU/requests |

Official sources: https://supabase.com/pricing ; https://firebase.google.com/products/cloud-messaging ;
https://resend.com/pricing ; https://developers.cloudflare.com/workers/platform/pricing/ .
These are starting points, not promises of unlimited free usage. Check provider
terms on your submission date. Domain purchase, sending eligibility, network,
hardware and LLM charges are separate. Do not assume a ChatGPT subscription
includes model API usage. An actually used local model is acceptable with hardware
and latency disclosed. A deterministic fixture must not be presented as LLM inference.

## Cost evidence you submit
Complete `templates/tool_cost_ledger.csv` and `templates/model_usage.csv`:
- Actual provider/service/plan, purpose, current official pricing URL and checked date.
- Local/fixture/live mode, request IDs, quantities, token counts and cache hits.
- Gross usage cost, free allowance or promotional credit applied, actual cash cost.
- One-time setup cost separately from recurring operating cost.
- Marginal cost per completed incident and projected monthly cost for the same load.
- Included and excluded hosting, storage, egress, model, notification and hardware costs.
- Retry/error costs and configuration used to stop excessive calls.

Benchmark: **100 incident investigations + 500 read-only assistant questions +
100 approved notifications in a 30-day month**. Measure a sample of at least
10 investigations and 20 questions; record observed workload and extrapolation.
State notification fan-out and messages per approval. Do not charge the full
monthly free allowance anew to every incident. Model free tiers as account-wide.

Cost/run = attributable measured usage cost / completed runs. Report failed-run
costs separately and include them in total monthly estimates. If denominators
exclude failures, say so. Report currency and FX date for any converted estimate.
Cost comparisons must preserve success rate, features, latency and safety checks.

Suggested development ceiling: INR 500 per team, configurable downward. This is
an exercise planning budget, not permission to spend or a required purchase.
No paid tool is necessary to earn full marks. A zero invoice needs measured usage
and quota evidence; 'free' is not a measurement.

## Engineering expectations
Keep credentials server-side, use scoped keys and separate test accounts. Enforce
an application recipient allowlist and authenticate webhook deliveries. Model
provider acceptance, delivery and read/acknowledgement as different events.
Bound retries, honour retry headers for safe reads, persist idempotency keys for
writes, and retain a redacted trace. Put an application call/attempt budget around
agents. Consider caching stable reference data and using a smaller/local model
for routine questions; measure the effect before claiming savings.
