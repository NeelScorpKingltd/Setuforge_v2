# Final submission

Submit one ZIP named `TEAM_NAME_SetuForge_Submission.zip`, with:

```
TEAM_NAME_SetuForge_Submission/
  approach_and_results.pdf
  product.md
  architecture.md
  codebase/
    README.md
    dependency lock files
    application source and versioned prompts
    migrations or runtime schema
    tests and test commands
    .env.example
  evidence/
    scenario_results.csv
    trace.jsonl
    tool_cost_ledger.csv
    model_usage.csv
    live_integration_receipts/  (redacted)
    demo.md
```

## approach_and_results.pdf
Suggested 8–12 pages; concise evidence is more useful than padding. Include:
1. Client/user problem, observed evidence and quantified consequences.
2. Stakeholders, constraints, assumptions, unknowns and data-audit findings.
3. Success measures, chosen MVP scope and prioritized requirements.
4. Alternatives considered and why you selected this systematic approach.
5. A worked incident: inputs -> tools -> failed/validated plan -> human decision.
6. Scenario results, failure recovery, security checks and known limitations.
7. Live tool proof, measured cost/latency, benchmark projection and trade-offs.
8. Business readout: recommendation, residual risk and what the MVP cannot claim.

## product.md
Complete product specification: user roles, problem, journeys, functional behaviour,
state/status meanings, requirements with IDs, acceptance criteria, business rules,
permissions, metrics, edge cases, notification behaviour, scope and open questions.
Update it to match the final product. Do not substitute a stack list for requirements.

## architecture.md
Describe what you actually implemented: components, data flow, relationships,
calculation boundaries, state machine, APIs/tools, authorization, concurrency,
idempotency, approval revalidation, provider integration, secrets, deployment,
observability, costs, alternatives and limits. Include a diagram and trace one write.
Explain where language-model judgement ends and enforced rules begin.

## Codebase
A reviewer must be able to run it from a clean checkout using the README. Include
pinned dependencies/lockfiles, seed/import instructions, migrations, test commands,
local/fixture/live modes, secret placeholders and dependency/licence acknowledgements.
Do not submit populated .env files, credentials, private classmate details or copied
third-party source without a right to redistribute it. Record reused public code and
what your team added. A link alone is insufficient if the runnable source is missing.

## Evidence
Record expected versus actual for all 20 scenarios: pass, fail, or not implemented.
Use stable incident/plan/version/source IDs. Include actual tool inputs, redacted
outputs, timings and failure/retry records. Keep raw secret-bearing provider logs out.
For live proof record provider request ID, server time, destination alias and outcome;
show a recipient view with consent and redaction. Do not label provider acceptance
as delivered/read unless you have the corresponding evidence.

## Seven-minute demo
- 0:00–1:00: Explain client, data findings and success measure.
- 1:00–3:00: Investigate a disruption; show a genuinely invalid proposal rejected
  and a revised verified plan. The planner may succeed first on some inputs; use a
  supplied invalid proposal to exercise validation rather than force every run to fail.
- 3:00–4:00: Show approver authorization, approval persistence and live notification.
- 4:00–5:00: Show one runtime failure and recovery, or a correct blocked outcome.
- 5:00–6:00: Ask two operations questions and inspect their evidence.
- 6:00–7:00: Explain actual tool usage, spend, limitations and next priorities.
The judge may change a capacity, deadline, role or budget input during Q&A.

## Complete before hand-in
- [ ] All four main deliverables plus evidence included; templates replaced with your work.
- [ ] Seed snapshot preserved and runtime state isolated.
- [ ] One valid plan, one invalid plan and one no-feasible-plan case demonstrated.
- [ ] Authorization, stale-plan, concurrency and duplicate-send checks exercised.
- [ ] 20 scenario outcomes recorded honestly; failures remain visible.
- [ ] Two real external integrations demonstrated and redacted evidence included.
- [ ] Model mode truthful; one actual local/hosted LLM interaction demonstrated.
- [ ] Costs and benchmark projection recorded with assumptions and dated pricing.
- [ ] Clean setup instructions verified; no secrets or private contacts in ZIP.
