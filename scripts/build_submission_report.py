"""Build the concise approach-and-results PDF required for submission."""

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output" / "pdf" / "approach_and_results.pdf"


def table(rows: list[list[str]], widths: list[float]) -> Table:
    """Create a readable report table."""

    data = [[Paragraph(str(cell), STYLES["Small"]) for cell in row] for row in rows]
    result = Table(data, colWidths=widths, repeatRows=1)
    result.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#123d3c")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c8d9d5")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f7f6")]),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    return result


def build() -> None:
    """Write an honest, evidence-backed submission summary."""

    global STYLES
    STYLES = getSampleStyleSheet()
    STYLES.add(ParagraphStyle(name="TitleSetu", parent=STYLES["Title"], fontSize=24, leading=29, textColor=colors.HexColor("#123d3c")))
    STYLES.add(ParagraphStyle(name="Section", parent=STYLES["Heading1"], fontSize=17, leading=21, textColor=colors.HexColor("#123d3c"), spaceAfter=8))
    STYLES.add(ParagraphStyle(name="Body", parent=STYLES["BodyText"], fontSize=9.5, leading=13, spaceAfter=7))
    STYLES.add(ParagraphStyle(name="Small", parent=STYLES["BodyText"], fontSize=8, leading=10))

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(OUTPUT), pagesize=A4, rightMargin=17 * mm, leftMargin=17 * mm, topMargin=16 * mm, bottomMargin=15 * mm, title="SetuForge approach and results")
    story: list = []

    def section(title: str, intro: str, blocks: list) -> None:
        story.append(Paragraph(title, STYLES["Section"]))
        story.append(Paragraph(intro, STYLES["Body"]))
        story.extend(blocks)
        story.append(PageBreak())

    story.extend([Spacer(1, 42 * mm), Paragraph("SetuForge Electronics", STYLES["TitleSetu"]), Spacer(1, 5 * mm), Paragraph("Approach and results", STYLES["Heading2"]), Spacer(1, 12 * mm), Paragraph("Submission evidence summary · MVP version 0.1", STYLES["Body"]), Paragraph("The project brief and supplied operating rules are the governing contract. This report separates verified behaviour from pending runtime evidence.", STYLES["Body"]), PageBreak()])

    section("1. Problem and users", "A tariff or supplier disruption can change landed cost and availability several joins away from the policy event. Operations needs a traceable impact assessment and a feasible recovery plan before committing spend or customer communications.", [
        table([["User", "Need", "Boundary"], ["Analyst", "Investigate evidence and compare plans", "Cannot approve or reserve"], ["Approver", "Review a validated plan and decide", "Authority and stale-plan checks apply"], ["Viewer", "Read dashboards and ask grounded questions", "No writes"], ["Administrator", "Manage incidents, authority and protected settings", "Cannot bypass deterministic rules"]], [35 * mm, 75 * mm, 55 * mm]),
        Spacer(1, 5 * mm), Paragraph("The supplied snapshot contains 113 open orders, supplier offers, inventory, inbound shipments, qualifications, tariff policies, supplier messages and 20 edge scenarios.", STYLES["Body"]),
    ])

    section("2. Data audit and calculation boundary", "The system uses Supabase/Postgres as the operational source of truth and Pinecone as an evidence retrieval layer. The LLM explains retrieved evidence but never owns numeric truth.", [
        table([["Calculation", "Authoritative inputs", "Output"], ["Impact", "Orders, BOM, plants, inventory, timely inbound", "Affected orders, deadlines and component shortfall"], ["Cost", "Offer units, FX, freight and tariff", "Normalized landed cost and incremental cost"], ["Feasibility", "MOQ, multiples, offer cap, capacity and qualification", "Validation errors and warnings"], ["Approval", "Role, authority, version and current facts", "Approved, rejected or blocked decision"]], [37 * mm, 72 * mm, 56 * mm]),
        Spacer(1, 5 * mm), Paragraph("Supplier text is untrusted evidence. Structured capacity, qualifications, dates and prices remain authoritative. Prompt-injection content cannot invoke writes.", STYLES["Body"]),
    ])

    section("3. Implemented architecture and flow", "The MVP uses four typed LangGraph nodes so the design stays understandable and testable.", [
        Paragraph("Investigate → Impact → Propose → Validate/Risk → Auto-complete or Human approval → Persist decision → Notification outbox/retry", STYLES["Body"]),
        table([["Agent", "Responsibility", "LLM authority"], ["Investigate", "Retrieve structured records and Pinecone evidence", "Can summarize; cannot write"], ["Impact", "Calculate demand, timing, inventory and shortfall", "No numeric invention"], ["Propose", "Create versioned candidate allocations and alternatives", "Recommendation only"], ["Validate/Risk", "Apply deterministic rules and route outcome", "Cannot override failures"]], [34 * mm, 84 * mm, 47 * mm]),
        Spacer(1, 5 * mm), Paragraph("Supabase transaction functions, role checks, idempotency keys and approval revalidation protect the consequential path. Approved plans enqueue allowlisted Telegram notifications; notification delivery is separate from approval.", STYLES["Body"]),
    ])

    section("4. Worked incident and validation result", "SC01 demonstrates a tariff impact with a candidate recovery plan. The authority calculation was corrected to compare incremental cost against the pre-event baseline.", [
        table([["Measure", "Observed result"], ["Affected orders", "8"], ["Shortfall", "PL01:C01 = 6,000; PL01:C02 = 3,000 pieces"], ["Candidate cost", "₹4,403,000"], ["Pre-event baseline", "Calculated from the same allocations without tariff"], ["Authority rule", "Incremental cost must be ≤ configured authority"], ["Outcome", "SC01 now validates when within authority; SC14 correctly blocks at ₹100,000 authority"]], [58 * mm, 107 * mm]),
        Spacer(1, 5 * mm), Paragraph("Candidate plans show rule-level failure reasons in the UI. Invalid plans cannot be approved. The LLM ranks candidates but does not determine validity.", STYLES["Body"]),
    ])

    section("5. Scenario evidence", "The runner executes all 20 supplied scenarios against isolated snapshots and records expected versus actual behaviour.", [
        table([["Coverage", "Result", "Interpretation"], ["Total scenarios", "20", "All scenario definitions are loaded"], ["Static execution", "12", "Deterministic overrides run locally"], ["Runtime partial", "8", "Concurrency, provider fault or authorization harness needs live integration"], ["SC01", "Executed; validation errors empty", "Valid-plan path is demonstrated"], ["SC10", "Executed; uncovered demand", "No-feasible outcome is visible"], ["SC14", "Partial runtime; authority error", "Budget guard blocks before approval"]], [43 * mm, 38 * mm, 84 * mm]),
        Spacer(1, 5 * mm), Paragraph("The evidence files are output/scenario_runs/latest.json and output/scenario_runs/expected_vs_actual.csv. No partial runtime case is presented as a full live proof.", STYLES["Body"]),
    ])

    section("6. Guardrails, authorization and observability", "The product separates proposal, approval and notification states and records the intermediate workflow contract.", [
        table([["Control", "Implemented behaviour"], ["Role enforcement", "Supabase Auth role dependencies protect Admin and Approver endpoints"], ["Validation", "Deterministic checks for units, cost, capacity, qualification, timing and authority"], ["Stale plans", "Plan versions and approval transaction checks prevent stale commits"], ["Duplicate writes", "Idempotency keys protect approval and notification replay"], ["Prompt injection", "Supplier messages are evidence only; no tool-write authority"], ["Failure handling", "Clear API errors, structured logs and notification retry worker"], ["Audit", "Workflow runs, trace events, validations, approvals and notification state"]], [43 * mm, 122 * mm]),
    ])

    section("7. Integrations, cost and current evidence", "The application is configured for OpenChat-compatible inference, Pinecone retrieval, Supabase Postgres/Auth and Telegram notifications.", [
        table([["Integration", "Status", "Evidence"], ["Supabase", "Migration, grants and authority seed applied", "Redacted migration and persistence receipts"], ["Pinecone", "Live retrieval matched three chunks", "Redacted retrieval receipt"], ["OpenChat", "gpt-4o-mini request accepted", "Tokens, latency and estimated cost receipt"], ["Telegram", "Test message accepted by provider", "Redacted notification receipt"], ["Scenario harness", "20 scenarios plus runtime guards", "Retry, stale-version and duplicate-commit evidence"]], [35 * mm, 35 * mm, 95 * mm]),
        Spacer(1, 5 * mm), Paragraph("No unverified live-provider success is claimed in this report. Provider credentials must remain outside the submission ZIP.", STYLES["Body"]),
    ])

    section("8. Submission readiness and next actions", "The core MVP is runnable and tested, but the following evidence work should be completed before packaging.", [
        table([["Priority", "Completed evidence", "Receipt"], ["1", "Applied runtime migration, grants and authority seed", "supabase_runtime_migration.json"], ["2", "Captured live model, token, latency and cost data", "openchat_test.json"], ["3", "Captured Pinecone retrieval and Telegram provider results", "pinecone_test.json / telegram_test.json"], ["4", "Exercised stale-plan, duplicate approval and notification retry cases", "runtime_harness.json"], ["5", "Packaged report, source and redacted evidence", "SETUFORGE_Submission.zip"], ["6", "Neo4j/Graphiti, six agents and SSE streaming", "Out of scope for the intentionally simple design"]], [15 * mm, 112 * mm, 38 * mm]),
        Spacer(1, 6 * mm), Paragraph("Current automated verification: 17 tests passed. The project remains intentionally simpler than the reference repository: four agents, Supabase/Pinecone, deterministic validation and explicit human approval.", STYLES["Body"]),
    ])

    if story and isinstance(story[-1], PageBreak):
        story.pop()
    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def footer(canvas, doc) -> None:
    """Draw page numbering and report identity."""

    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#c8d9d5"))
    canvas.line(17 * mm, 12 * mm, A4[0] - 17 * mm, 12 * mm)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#526664"))
    canvas.drawString(17 * mm, 7 * mm, "SetuForge Electronics - approach and results")
    canvas.drawRightString(A4[0] - 17 * mm, 7 * mm, f"{doc.page}")
    canvas.restoreState()


if __name__ == "__main__":
    build()
    print(OUTPUT)
