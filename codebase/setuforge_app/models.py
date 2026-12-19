"""Small, shared domain models used by the deterministic services."""

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, Field


class AssistantRequest(BaseModel):
    """Read-only operations question submitted by an authenticated user."""

    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = None


class AssistantResponse(BaseModel):
    """Grounded answer and its structured evidence references."""

    answer: str
    # Retrieval scores are numeric and metadata is nested, so evidence is
    # intentionally unstructured at this API boundary.
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    model_used: str
    conversation_id: str | None = None


class ApprovalRequest(BaseModel):
    """Authenticated approver decision for one immutable plan version."""

    plan_version: int = Field(ge=1)
    decision: Literal["APPROVE", "REJECT"]
    idempotency_key: str = Field(min_length=8, max_length=120)


class ConversationSummary(BaseModel):
    """Conversation visible to its authenticated owner."""

    conversation_id: str
    title: str
    created_at: str
    updated_at: str


class ConversationMessage(BaseModel):
    """Persisted assistant conversation message."""

    role: Literal["user", "assistant"]
    content: str
    created_at: str


class EvidenceRefModel(BaseModel):
    """Serializable source reference attached to an agent handoff."""

    source_type: str
    source_id: str
    observed_at: str = ""


class InvestigationResult(BaseModel):
    """Evidence gathered by the Investigate Agent."""

    incident_id: str
    affected_orders: list[str] = Field(default_factory=list)
    structured_evidence: list[dict[str, Any]] = Field(default_factory=list)
    document_evidence: list[dict[str, Any]] = Field(default_factory=list)
    constraints: list[str] = Field(default_factory=list)
    evidence_refs: list[EvidenceRefModel] = Field(default_factory=list)


class ImpactResult(BaseModel):
    """Deterministic demand, deadline and supply-gap output."""

    incident_id: str
    affected_orders: list[str] = Field(default_factory=list)
    requirements: dict[str, int] = Field(default_factory=dict)
    production_deadlines: dict[str, str] = Field(default_factory=dict)
    available_inventory: dict[str, int] = Field(default_factory=dict)
    timely_inbound: dict[str, int] = Field(default_factory=dict)
    shortfall: dict[str, int] = Field(default_factory=dict)
    evidence_refs: list[EvidenceRefModel] = Field(default_factory=list)


class PlanProposal(BaseModel):
    """Versioned candidate allocation created by the Propose Agent."""

    plan_id: str
    incident_id: str
    version: int = 1
    allocations: list[dict[str, Any]] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    candidate_cost_inr: float = 0.0
    evidence_refs: list[EvidenceRefModel] = Field(default_factory=list)


class ValidationResult(BaseModel):
    """Independent validation and risk classification."""

    status: Literal["VALID", "INVALID", "NO_FEASIBLE_PLAN", "ESCALATE"]
    risk: Literal["LOW", "MEDIUM", "HIGH"] = "LOW"
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    calculations: dict[str, float] = Field(default_factory=dict)
    evidence_refs: list[EvidenceRefModel] = Field(default_factory=list)


@dataclass(frozen=True)
class Offer:
    """Normalized offer values required by the allocation validator."""

    offer_id: str
    supplier_id: str
    component_id: str
    price_per_quote_unit: float
    pieces_per_quote_unit: int
    freight_per_piece_inr: float
    currency: str
    moq_pieces: int
    order_multiple_pieces: int
    offer_cap_pieces: int
    supplier_capacity_pieces: int
    supplier_active: bool = True
    qualification_valid: bool = True
    arrives_before_deadline: bool = True
    quote_current: bool = True
    capacity_current: bool = True
    tariff_rate: float = 0.0


@dataclass(frozen=True)
class Allocation:
    """A proposed quantity purchased through one offer."""

    offer_id: str
    supplier_id: str
    component_id: str
    quantity_pieces: int


@dataclass
class RuleValidationResult:
    """Rule-by-rule deterministic result used by the planning validator."""

    valid: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    calculations: dict[str, float] = field(default_factory=dict)
    evidence: list[dict[str, str]] = field(default_factory=list)


def as_jsonable(value: Any) -> Any:
    """Convert simple domain objects into JSON-safe values for API responses."""

    if hasattr(value, "__dict__"):
        return value.__dict__
    return value
