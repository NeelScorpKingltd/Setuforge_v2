"""Smoke tests for the declarative four-agent workflow."""

import asyncio

from setuforge_app.config import Settings
from setuforge_app.graph import build_workflow_graph


def test_question_takes_automatic_route_without_provider_credentials():
    """Read-only questions should not enter the human approval route."""

    graph = build_workflow_graph(Settings(openchat_api_key=""))
    result = asyncio.run(graph.ainvoke({"operation": "QUESTION", "question": "What changed?"}))
    assert result["route"] == "AUTO_COMPLETE"


def test_incident_without_source_data_escalates_honestly():
    """An unconfigured incident must not fabricate a feasible plan."""

    graph = build_workflow_graph(Settings(openchat_api_key=""))
    result = asyncio.run(graph.ainvoke({"operation": "INCIDENT", "incident_id": "EVT001"}))
    assert result["route"] == "HUMAN_REQUIRED"
    assert result["validation"]["status"] == "ESCALATE"
