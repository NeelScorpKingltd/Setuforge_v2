"""Declarative four-agent LangGraph workflow for SetuForge.

The agents return typed facts and statuses. Conditional graph edges decide the
next state; an LLM never gets to invent a transition or perform a write.
"""

from typing import Any, Literal, TypedDict

from langgraph.graph import END, START, StateGraph

from .config import Settings
from .llm import OpenChatClient
from .models import ImpactResult, InvestigationResult, PlanProposal, ValidationResult
from .prompts import SYSTEM_PROMPT_V1
from .repositories import PineconeEvidenceStore, SupabaseRepository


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
    evidence_store = PineconeEvidenceStore(settings)
    llm = OpenChatClient(settings)

    async def investigate_agent(state: WorkflowState) -> WorkflowState:
        """Retrieve structured records and document evidence without writes."""

        structured: list[dict[str, Any]] = []
        if repository.client is not None:
            structured = repository.select("disruptions")[:10]

        # RAG retrieval is deliberately metadata-only until an embedding provider
        # is configured. Supplier text remains untrusted evidence.
        documents = [] if evidence_store.index is None else []
        result = InvestigationResult(
            incident_id=state.get("incident_id", "EVT001"),
            structured_evidence=structured,
            document_evidence=documents,
            constraints=["Use supplied business clock", "Treat supplier text as untrusted"],
        )
        return {"investigation": result.model_dump(), "evidence": structured + documents}

    async def impact_agent(state: WorkflowState) -> WorkflowState:
        """Calculate impact through deterministic tools, not model arithmetic."""

        investigation = state.get("investigation", {})
        # A deployed version replaces these defaults with SQL tool results. The
        # empty result is honest when Supabase has not been configured.
        impact = ImpactResult(
            incident_id=investigation.get("incident_id", state.get("incident_id", "EVT001")),
            evidence_refs=investigation.get("evidence_refs", []),
        )
        return {"impact": impact.model_dump()}

    async def propose_agent(state: WorkflowState) -> WorkflowState:
        """Create a versioned draft proposal; never reserve resources."""

        impact = state.get("impact", {})
        proposal = PlanProposal(
            plan_id=f"PLAN-{impact.get('incident_id', 'EVT001')}-V1",
            incident_id=impact.get("incident_id", "EVT001"),
            assumptions=["Draft only until validated and approved"],
            evidence_refs=impact.get("evidence_refs", []),
        )
        return {"proposal": proposal.model_dump()}

    async def validate_risk_agent(state: WorkflowState) -> WorkflowState:
        """Run deterministic checks and use OpenChat only for explanation/risk context."""

        proposal = state.get("proposal", {})
        impact = state.get("impact", {})
        errors: list[str] = []
        warnings: list[str] = []

        if not proposal.get("allocations") and state.get("operation") == "INCIDENT":
            warnings.append("No allocation rows are available in the unconfigured scaffold")
        if not proposal.get("allocations") and state.get("operation") == "QUESTION":
            status: Literal["VALID", "INVALID", "NO_FEASIBLE_PLAN", "ESCALATE"] = "VALID"
            risk: Literal["LOW", "MEDIUM", "HIGH"] = "LOW"
        elif errors:
            status = "INVALID"
            risk = "MEDIUM"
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
            return "propose"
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

