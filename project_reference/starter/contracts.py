"""Suggested boundaries, not mandatory architecture or completed application.

Implement your own application, data access, authorization, calculations, planner,
validation, persistence, agent calls and provider integrations.
"""
from dataclasses import dataclass
from typing import Protocol

@dataclass(frozen=True)
class Allocation:
    offer_id: str
    quantity_pieces: int

@dataclass(frozen=True)
class EvidenceRef:
    source_type: str
    source_id: str
    observed_at: str

class OperationalTools(Protocol):
    def trace_impact(self,event_id:str)->dict: ...
    def read_capacity(self,supplier_id:str)->dict: ...
    def evaluate_plan(self,allocations:list[Allocation],snapshot_version:str)->dict: ...
    def propose_plan(self,event_id:str)->dict: ...
    def approve_plan(self,plan_id:str,plan_version:int,actor_id:str,idempotency_key:str)->dict: ...
    def notify_approved_plan(self,plan_id:str,recipient_id:str,idempotency_key:str)->dict: ...

# Persist actor identity from verified authentication; never trust actor_id alone.
# A provider acknowledgement is not proof that a human received/read a message.
