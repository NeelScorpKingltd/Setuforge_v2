# Source provenance and competition context

## Reference inspected
Repository: https://github.com/akarshrajsingh7/supplychain-copilot
Pinned commit: `c69bf71c728c6b2a3c4f61b54830363ed186aa13`. Retrieved: 5 December 2026.
The machine-readable path/URL/hash manifest is `data/upstream_reference_manifest.json`.

The repository supplies synthetic graph data, a tariff event, a generator, a data
guide and a judging-alignment document. Its example is a local hackathon prototype,
not a production ERP deployment or an official competition dataset.

Its judging-alignment document reports four themes: tool use/steps, reliability and
recovery, harness creativity and a working demo. It references `IMG_5014.HEIC` and
`IMG_5015.HEIC`, but those original slides were not present in the inspected tree.
We have not independently authenticated the competition rules or organizer data.
The five 1–5 criteria in this pack are the course assessment requested for students,
not claimed to be the original competition scoring system.

## How this pack uses the reference
We retained the broad business pattern: disruption -> impact investigation ->
constrained mitigation -> verification -> approval -> evidence-grounded questions.
SetuForge's company, records, generator, scenario definitions, scaffolding and
assignment text were newly created for this classroom pack. They are not the
upstream fixture relabelled. This wider fixture uses INR, three Indian plants,
24 tables, 120 orders and additional safety/reliability cases.

No explicit repository licence was found in the inspected file tree. Original
source/data files are therefore linked rather than redistributed in this pack.
Students who inspect or reuse upstream code must record attribution, check reuse
permissions and explain their own contribution. Follow upstream links for the
original fixtures; do not claim them as your own dataset or deliver a copied app.

## Business context and technical references
- Real company context: MillerKnoll describes tariff/disruption scenario planning:
  https://www.kinaxis.com/en/news/press-releases/2025/kinaxis-launches-tariff-response-solution-help-supply-chains-adapt
- SQLite transactions: https://www.sqlite.org/lang_transaction.html
- PostgreSQL transaction isolation: https://www.postgresql.org/docs/current/transaction-iso.html
- OWASP prompt injection guidance: https://genai.owasp.org/llmrisk/llm01-prompt-injection/
- Constraint optimization (optional): https://developers.google.com/optimization
- Provider pricing sources are in TOOL_AND_COST_GUIDE.md.

The starter utilities do not install or execute upstream code. No live credentials
or student recipient identities are included. All exercise tariff rules are fictional.

To retrieve the exact inspected upstream files without executing them, run
`python scripts/fetch_upstream_reference.py --output runtime/upstream_reference`.
The script verifies the hashes in the source manifest and keeps those downloads
separate from this classroom dataset. Internet access is required.
