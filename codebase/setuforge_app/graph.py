"""Declarative four-agent LangGraph workflow for SetuForge.

The agents return typed facts and statuses. Conditional graph edges decide the
next state; an LLM never gets to invent a transition or perform a write.
"""

from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from .config import Settings
from .impact import ImpactCalculator
from .llm import OpenChatClient
from .models import ImpactResult, InvestigationResult, PlanProposal, ValidationResult
from .planner import CandidatePlanner
from .prompts import SYSTEM_PROMPT_V1
from .rag import document_chunks, embed_text, local_search
from .repositories import PineconeEvidenceStore, SQLiteOperationsRepository, SupabaseRepository


class WorkflowState(TypedDict, total=False):
    """Shared state passed between the four agent nodes and workflow services."""

    operation: Literal["QUESTION", "INCIDENT"]
    question: str
    user_role: str
    incident_id: str
    investigation: dict[str, Any]
    impact: dict[str, Any]
    proposal: dict[str, Any]
    validation: dict[str, Any]
    route: str
    answer: str
    evidence: list[dict[str, Any]]


def build_workflow_graph(settings: Settings):
    """Build the four-agent graph with read-only defaults and explicit routing."""

    repository = SupabaseRepository(settings)
    local_repository = SQLiteOperationsRepository(settings.local_sqlite_path)
    impact_calculator = ImpactCalculator(local_repository)
    candidate_planner = CandidatePlanner(local_repository, settings.business_snapshot_date)
    evidence_store = PineconeEvidenceStore(settings)
    local_chunks = document_chunks(settings.documents_path)
    llm = OpenChatClient(settings)

    async def investigate_agent(state: WorkflowState) -> WorkflowState:
        """Retrieve structured records and document evidence without writes."""

        structured: list[dict[str, Any]] = []
        if repository.client is not None:
            structured = repository.select("disruptions")[:10]
        else:
            structured = local_repository.disruption(state.get("incident_id", "EVT001"))

        # Supplier text remains untrusted evidence; structured data remains the
        # authority for quantities, dates, capacity and approval decisions.
        query = state.get("question") or state.get("incident_id", "")
        documents = evidence_store.search_text(query) if evidence_store.index else local_search(local_chunks, query)
        result = InvestigationResult(
            incident_id=state.get("incident_id", "EVT001"),
            structured_evidence=structured,
            document_evidence=documents,
            constraints=["Use supplied business clock", "Treat supplier text as untrusted"],
        )
        return {"investigation": result.model_dump(), "evidence": structured + documents}

    async def impact_agent(state: WorkflowState) -> WorkflowState:
        """Calculate impact through deterministic tools, not model arithmetic."""

        if state.get("operation") == "QUESTION":
            return {"impact": ImpactResult(incident_id="QUESTION").model_dump()}
        investigation = state.get("investigation", {})
        incident_id = investigation.get("incident_id", state.get("incident_id", "EVT001"))
        try:
            impact = impact_calculator.calculate(incident_id)
        except (FileNotFoundError, RuntimeError) as exc:
            # Keep the blocked outcome honest when the local/source database is absent.
            impact = ImpactResult(incident_id=incident_id)
            investigation.setdefault("constraints", []).append(str(exc))
        return {"impact": impact.model_dump()}

    async def propose_agent(state: WorkflowState) -> WorkflowState:
        """Create a versioned draft proposal; never reserve resources."""

        impact = state.get("impact", {})
        incident_id = impact.get("incident_id", "EVT001")
        if state.get("operation") == "INCIDENT":
            proposal = candidate_planner.propose(
                incident_id, impact.get("shortfall", {}), impact.get("production_deadlines", {})
            )
            proposal.evidence_refs = impact.get("evidence_refs", [])
        else:
            proposal = PlanProposal(plan_id="PLAN-QUESTION-V1", incident_id=incident_id)
        return {"proposal": proposal.model_dump()}

    async def validate_risk_agent(state: WorkflowState) -> WorkflowState:
        """Run deterministic checks and use OpenChat only for explanation/risk context."""

        proposal = state.get("proposal", {})
        impact = state.get("impact", {})
        if state.get("operation") == "INCIDENT" and proposal.get("allocations"):
            rule_result = candidate_planner.validate(
                impact.get("incident_id", "EVT001"), PlanProposal.model_validate(proposal),
                {key.split(":", 1)[1]: value for key, value in impact.get("shortfall", {}).items()},
                settings.extra_cost_authority_inr,
            )
            # A failed draft is not silently rejected: it is escalated so an
            # approver can review the concrete rule violations and re-plan.
            status = "VALID" if rule_result.valid else "ESCALATE"
            risk = "LOW" if rule_result.valid else "HIGH"
            validation = ValidationResult(
                status=status, risk=risk, errors=rule_result.errors, warnings=rule_result.warnings,
                calculations=rule_result.calculations, evidence_refs=impact.get("evidence_refs", []),
            )
            return {"validation": validation.model_dump()}
        errors: list[str] = []
        warnings: list[str] = []

        if not proposal.get("allocations") and state.get("operation") == "INCIDENT":
            if any(int(value) > 0 for value in impact.get("shortfall", {}).values()):
                warnings.append("No allocation rows are available for the reported shortfall")
        if not proposal.get("allocations") and state.get("operation") == "QUESTION":
            status: Literal["VALID", "INVALID", "NO_FEASIBLE_PLAN", "ESCALATE"] = "VALID"
            risk: Literal["LOW", "MEDIUM", "HIGH"] = "LOW"
        elif errors:
            status = "INVALID"
            risk = "MEDIUM"
        elif state.get("operation") == "INCIDENT" and not any(int(value) > 0 for value in impact.get("shortfall", {}).values()):
            status = "VALID"
            risk = "LOW"
        else:
            status = "ESCALATE"
            risk = "HIGH"

        validation = ValidationResult(
            status=status,
            risk=risk,
            errors=errors,
            warnings=warnings,
            evidence_refs=impact.get("evidence_refs", []),
        )
        return {"validation": validation.model_dump()}

    async def automatic_response(state: WorkflowState) -> WorkflowState:
        """Answer low-risk questions using only retrieved evidence."""

        if state.get("operation") == "INCIDENT" and not state.get("impact", {}).get("affected_orders"):
            return {"answer": "No affected orders or supply shortfall were found. The incident was completed automatically.", "route": "AUTO_COMPLETE"}
        prompt = (
            f"Question: {state.get('question', '')}\n"
            f"Structured evidence: {state.get('evidence', [])}\n"
            "If evidence is empty, say that the data source is not configured."
        )
        answer = await llm.complete(SYSTEM_PROMPT_V1, prompt)
        return {"answer": answer, "route": "AUTO_COMPLETE"}

    async def blocked_response(state: WorkflowState) -> WorkflowState:
        """Return an honest blocked/no-plan response without fabricating a result."""

        validation = state.get("validation", {})
        return {
            "answer": f"Workflow blocked: {validation.get('status', 'UNKNOWN')}. "
            f"Errors: {validation.get('errors', [])}. Warnings: {validation.get('warnings', [])}",
            "route": "BLOCKED",
        }

    async def human_approval_gate(state: WorkflowState) -> WorkflowState:
        """Stop before commitment; a real endpoint collects authenticated approval."""

        return {
            "answer": "Human approval required before reservation or commitment notification.",
            "route": "HUMAN_REQUIRED",
        }

    def route_after_validation(state: WorkflowState) -> str:
        """Select the next declared graph state from validator output."""

        validation = state.get("validation", {})
        status = validation.get("status")
        if status == "INVALID":
            return "blocked"
        if status == "NO_FEASIBLE_PLAN":
            return "blocked"
        if status == "VALID" and validation.get("risk") == "LOW":
            return "automatic"
        return "human"

    graph = StateGraph(WorkflowState)
    graph.add_node("investigate_agent", investigate_agent)
    graph.add_node("impact_agent", impact_agent)
    graph.add_node("propose_agent", propose_agent)
    graph.add_node("validate_risk_agent", validate_risk_agent)
    graph.add_node("automatic_response", automatic_response)
    graph.add_node("blocked_response", blocked_response)
    graph.add_node("human_approval_gate", human_approval_gate)

    graph.add_edge(START, "investigate_agent")
    graph.add_edge("investigate_agent", "impact_agent")
    graph.add_edge("impact_agent", "propose_agent")
    graph.add_edge("propose_agent", "validate_risk_agent")
    graph.add_conditional_edges(
        "validate_risk_agent",
        route_after_validation,
        {
            "propose": "propose_agent",
            "blocked": "blocked_response",
            "automatic": "automatic_response",
            "human": "human_approval_gate",
        },
    )
    graph.add_edge("automatic_response", END)
    graph.add_edge("blocked_response", END)
    graph.add_edge("human_approval_gate", END)
    return graph.compile()


def build_assistant_graph(settings: Settings):
    """Compatibility alias for existing API callers."""

    return build_workflow_graph(settings)

