"""Build the concise SetuForge high-level flow and ERD PDF.

The report intentionally stays at architecture and data-model level. It is
designed to remain within the requested 12-16 pages and uses only the standard
ReportLab document primitives so it can be rebuilt in a clean checkout.
"""

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    Preformatted,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "output" / "pdf" / "setuforge_high_level_flow_and_erd.pdf"


def build() -> None:
    """Create the PDF with a stable layout and page-level architecture sections."""

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(name="CoverTitle", parent=styles["Title"], fontSize=25, leading=30, alignment=TA_CENTER, textColor=colors.HexColor("#123d3c")))
    styles.add(ParagraphStyle(name="Section", parent=styles["Heading1"], fontSize=17, leading=21, textColor=colors.HexColor("#123d3c"), spaceAfter=8))
    styles.add(ParagraphStyle(name="Sub", parent=styles["Heading2"], fontSize=12, leading=15, textColor=colors.HexColor("#13786f"), spaceBefore=5, spaceAfter=5))
    styles.add(ParagraphStyle(name="BodySmall", parent=styles["BodyText"], fontSize=9.5, leading=13, spaceAfter=6))
    styles.add(ParagraphStyle(name="Small", parent=styles["BodyText"], fontSize=8, leading=10))
    styles.add(ParagraphStyle(name="CodeSmall", parent=styles["Code"], fontName="Courier", fontSize=7.2, leading=9))

    doc = SimpleDocTemplate(
        str(OUTPUT), pagesize=A4, rightMargin=17 * mm, leftMargin=17 * mm,
        topMargin=16 * mm, bottomMargin=15 * mm,
        title="SetuForge high-level flow and ERD",
        author="SetuForge project",
    )

    story = []

    def page(title: str, intro: str, body: list) -> None:
        story.append(Paragraph(title, styles["Section"]))
        story.append(Paragraph(intro, styles["BodySmall"]))
        story.extend(body)
        story.append(PageBreak())

    story.append(Spacer(1, 40 * mm))
    story.append(Paragraph("SetuForge Electronics", styles["CoverTitle"]))
    story.append(Spacer(1, 6 * mm))
    story.append(Paragraph("High-level flow and entity relationship model", styles["Heading2"]))
    story.append(Spacer(1, 12 * mm))
    story.append(Paragraph("Architecture companion for the supplied project brief", styles["BodyText"]))
    story.append(Spacer(1, 20 * mm))
    story.append(Paragraph("Scope: operational workflow, data lineage, PK/FK relationships, runtime state and analytics boundary.", styles["BodySmall"]))
    story.append(Paragraph("The supplied brief remains the governing rule book. This document does not replace deterministic validation, authorization or human approval.", styles["BodySmall"]))
    story.append(PageBreak())

    page("1. Design principles", "The system is deliberately split so that language-model flexibility cannot change operational truth.", [
        bullet_table([("Deterministic core", "Owns demand, stock, inbound, unit, FX, tariff, capacity, timing and authority calculations."), ("Evidence assistant", "Retrieves structured records and documents, then explains with citations."), ("Human decision", "Approver confirms risk and spend within authenticated authority."), ("Durable state", "Postgres records plan versions, approvals, reservations and notifications."), ("Analytics layer", "Reports usage, cost and performance without becoming the write path.")]),
    ])

    page("2. End-to-end operational flow", "A single incident moves through investigation, proposal, validation, decision and notification.", [
        Preformatted("""
  Incident event or question
        |
        v
  Investigate Agent -> retrieve structured and RAG evidence
        |
        v
  Impact Agent -> calculate demand, deadlines and shortfall
        |
        v
  Propose Agent -> versioned allocations and assumptions
        |
        v
  Validate/Risk Agent -> deterministic checks and risk class
        |                    |                    |
        | invalid             | low-risk/read-only | commit/critical
        v                    v                    v
     Revise              Auto response       Human approval
                                                   |
                                                   v
                                      Revalidate + atomic reservation
                                                   |
                                                   v
                                      Notification outbox and retries
        """, styles["CodeSmall"]),
        Paragraph("A blocked or no-feasible-plan result is a valid outcome. A proposal is never treated as purchased or delivered.", styles["BodySmall"]),
    ])

    page("3. Frontend flow", "The frontend is a glass-style operational workspace with role-sensitive actions.", [
        bullet_table([("Operations home", "Active disruptions, shortages, pending approvals and notification health."), ("Incident workspace", "Affected components, products, orders, deadlines, supply and evidence."), ("Plan comparison", "Pre-event, disrupted and candidate plans with cost and coverage."), ("Validation", "Rule-by-rule pass, fail, warning and source evidence."), ("Approval", "Authenticated approval or rejection with version and authority checks."), ("Assistant", "Read-only questions grounded in SQL and document evidence."), ("Audit and metrics", "State transitions, retries, model usage, latency and cost." )]),
    ])

    page("4. Authentication and authorization flow", "Authentication identifies the person; authorization determines the action that person may perform.", [
        Preformatted("""
  User -> Supabase Auth -> session token -> FastAPI
                                      |
                                      v
                           server-side role check
                                      |
                 +------------------+------------------+
                 |                  |                  |
              Analyst            Approver             Viewer
            investigate          approve             read only
             propose            reject                ask
        """, styles["CodeSmall"]),
        bullet_table([("Analyst", "May investigate and propose. Cannot approve or reserve."), ("Approver", "May approve within the authority limit after revalidation."), ("Viewer", "May read and ask questions. All writes are blocked."), ("Backend", "Never trusts browser-supplied role or actor ID." )]),
    ])

    page("5. Assistant and RAG boundary", "RAG adds document context; it does not replace SQL or deterministic calculations.", [
        Preformatted("""
  Question -> Declarative LangGraph state
                    |
          +---------+---------+
          |                   |
       SQL tools          Pinecone RAG
     structured facts   rules/messages/docs
          |                   |
          +---------+---------+
                    v
          OpenChat explanation
                    |
        cited answer or unknown
        """, styles["CodeSmall"]),
        bullet_table([("Structured facts", "Orders, inventory, capacity, offers and approvals come from Supabase/Postgres."), ("Document context", "Rules, tariff notices, qualifications and supplier messages come from Pinecone metadata."), ("LLM limit", "OpenChat cannot invent values or perform approval, reservation or notification writes."), ("Unknown handling", "The assistant states what evidence is missing instead of guessing." )]),
    ])

    page("6. Operational ERD overview", "The operational model is normalized because decisions require exact joins, constraints and transactional writes.", [
        Preformatted("""
  countries ----< plants ----< products ----< sales_order_lines >---- sales_orders >---- customers
      |             |              |                |                    |
      |             |              +----< bom >---- components           |
      |             |                                   |                 |
      +----< suppliers ----< supplier_offers >-----------+                 |
                    |               |                                      |
                    +----< qualifications                              plants
                    +----< supplier_capacity
                    +----< inbound_shipments >---- plants/components
  tariff_policies ----< disruptions
  historical_purchase_orders ---- historical_receipts
        """, styles["CodeSmall"]),
        Paragraph("The complete 24-table Mermaid ERD and relationship catalog are maintained in docs/ERD_AND_STAR_SCHEMA.md.", styles["BodySmall"]),
    ])

    page("7. Demand and supply lineage", "The core decision lineage follows one customer promise through product, BOM, component and supply records.", [
        bullet_table([("Demand", "sales_orders -> sales_order_lines -> products -> bom -> components"), ("Plant timing", "sales_orders -> plants.production_days -> production deadline"), ("Current stock", "inventory by plant/component, less reserved and quarantine quantities"), ("Timely inbound", "confirmed inbound by plant/component and production deadline"), ("Procurement", "supplier_offers -> suppliers -> capacity and qualifications"), ("Policy", "supplier origin + plant destination + HS code + import date -> tariff"), ("Evidence", "documents, supplier_messages and operational_events" )]),
    ])

    page("8. Primary and foreign keys", "PK/FK constraints protect joins and prevent accidental multiplication of demand or supply.", [
        key_table([
            ("plants", "plant_id", "country_code -> countries"),
            ("suppliers", "supplier_id", "country_code -> countries"),
            ("products", "product_id", "plant_id -> plants"),
            ("bom", "product_id + component_id", "product_id -> products; component_id -> components"),
            ("sales_orders", "order_id", "customer_id -> customers; plant_id -> plants"),
            ("sales_order_lines", "line_id", "order_id -> sales_orders; product_id -> products"),
            ("supplier_offers", "offer_id", "supplier_id; component_id; plant_id"),
            ("qualifications", "qualification_id", "supplier_id; component_id; plant_id"),
            ("historical_receipts", "receipt_id", "po_id -> historical_purchase_orders, unique"),
        ]),
    ])

    page("9. Runtime workflow data model", "The source tables remain evidence; application tables store the decision lifecycle.", [
        Preformatted("""
  incidents 1 ----< plans 1 ----< plan_allocations
                         |
                         +----< plan_validations
                         +----< approvals
                         +----< notifications
  assistant_usage and audit/tool traces are append-only evidence tables.
        """, styles["CodeSmall"]),
        bullet_table([("plans", "Versioned candidate allocations and cost summary."), ("plan_validations", "Independent rule results and messages."), ("approvals", "Decision, actor, version and idempotency key."), ("notifications", "Provider state, request ID, retry and recipient."), ("assistant_usage", "Model, latency, tokens and estimated cost." )]),
    ])

    page("10. Star schema option", "A star schema is useful for reporting, not for operational commitments.", [
        Preformatted("""
             dim_supplier   dim_component   dim_plant   dim_date
                    \             |             /          /
                     \            |            /          /
                        fact_plan_allocation
                               |
        fact_order_demand  fact_inventory_snapshot  fact_assistant_usage
        """, styles["CodeSmall"]),
        bullet_table([("Dimensions", "date, snapshot, supplier, component, product, plant, customer, order, offer, scenario, user."), ("Facts", "order demand, inventory, inbound supply, capacity, quote, plan allocation, validation, approval, notification and usage."), ("Grain", "One fact row must represent one clearly defined event or snapshot."), ("Use", "Dashboards, trend analysis, scenario results and cost reporting."), ("Do not use for", "Approval, reservation, authorization or concurrency-sensitive writes." )]),
    ])

    page("11. Supabase, Pinecone and OpenChat", "The providers have distinct responsibilities and are kept behind simple adapters.", [
        bullet_table([("Supabase", "Postgres source/runtime state, Auth and row-level security."), ("Pinecone", "Chunked document evidence and metadata retrieval."), ("OpenChat", "OpenAI-compatible /chat/completions explanation endpoint."), ("FastAPI", "API boundary, authentication checks and workflow endpoints."), ("LangGraph", "Declarative four-agent flow with conditional risk routing." )]),
        Paragraph("All keys remain server-side. Provider acceptance is not the same as delivered/read. Notification state must be durable and retryable.", styles["BodySmall"]),
    ])

    page("12. Implementation boundary and decision", "This design is intentionally small enough to implement and test without hiding critical rules behind agents.", [
        bullet_table([("Build first", "Four typed agent nodes, impact queries, deterministic validator, plan versions, approval revalidation and audit state."), ("Build next", "Supabase Auth/RLS, Pinecone ingestion, OpenChat grounding and notification outbox."), ("Measure", "Latency, model/tool usage, cost per incident, failed runs and scenario outcomes."), ("Keep explicit", "Proposed is not approved, approved is not purchased, protected is not delivered."), ("Final architecture", "Normalized operational Postgres plus read-only analytics star schema plus bounded RAG assistant." )]),
        Paragraph("The accompanying codebase is a deliberately simple scaffold. Complete transactional approval, provider receipts and all twenty scenario harnesses before claiming production readiness.", styles["BodySmall"]),
    ])

    # Remove the trailing page break generated by the final page.
    if story and isinstance(story[-1], PageBreak):
        story.pop()

    doc.build(story, onFirstPage=footer, onLaterPages=footer)


def bullet_table(rows: list[tuple[str, str]]) -> Table:
    """Create a compact two-column explanatory table."""

    data = [[Paragraph(f"<b>{left}</b>", getSampleStyleSheet()["BodyText"]), Paragraph(right, getSampleStyleSheet()["BodyText"])] for left, right in rows]
    table = Table(data, colWidths=[43 * mm, 125 * mm], hAlign="LEFT")
    table.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#e9f4f1")), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c8d9d5")), ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    return table


def key_table(rows: list[tuple[str, str, str]]) -> Table:
    """Create a compact primary-key and foreign-key catalog table."""

    data = [["Table", "Primary key", "Foreign key relationships"]] + [list(row) for row in rows]
    table = Table(data, colWidths=[43 * mm, 43 * mm, 82 * mm], repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#123d3c")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#c8d9d5")), ("FONTSIZE", (0, 0), (-1, -1), 7.8), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f7f6")]), ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return table


def footer(canvas, doc) -> None:
    """Draw a restrained footer and page number."""

    canvas.saveState()
    canvas.setStrokeColor(colors.HexColor("#c8d9d5"))
    canvas.line(17 * mm, 12 * mm, A4[0] - 17 * mm, 12 * mm)
    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(colors.HexColor("#526664"))
    canvas.drawString(17 * mm, 7 * mm, "SetuForge Electronics - high-level flow and ERD")
    canvas.drawRightString(A4[0] - 17 * mm, 7 * mm, f"{doc.page}")
    canvas.restoreState()


if __name__ == "__main__":
    build()
    print(OUTPUT)

