from setuforge_app.impact import ImpactCalculator
from setuforge_app.planner import CandidatePlanner
from setuforge_app.repositories import SQLiteOperationsRepository


def test_evt001_generates_a_traceable_draft_plan():
    repository = SQLiteOperationsRepository("data/setuforge_operations.db")
    impact = ImpactCalculator(repository).calculate("EVT001")
    proposal = CandidatePlanner(repository).propose("EVT001", impact.shortfall, impact.production_deadlines)
    assert proposal.plan_id == "PLAN-EVT001-V1"
    assert proposal.allocations
    assert proposal.candidate_cost_inr > 0
