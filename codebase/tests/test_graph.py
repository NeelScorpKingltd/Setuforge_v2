"""Smoke tests for the declarative four-agent workflow."""

import asyncio

from setuforge_app.config import Settings
from setuforge_app.graph import build_workflow_graph


def test_question_takes_automatic_route_without_provider_credentials():
    """Read-only questions should not enter the human approval route."""

    # Ignore a developer's local .env so this test never calls live providers.
    settings = Settings(_env_file=None, openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    graph = build_workflow_graph(settings)
    result = asyncio.run(graph.ainvoke({"operation": "QUESTION", "question": "What changed?"}))
    assert result["route"] == "AUTO_COMPLETE"


def test_incident_without_source_data_escalates_honestly():
    """An unconfigured incident must not fabricate a feasible plan."""

    settings = Settings(_env_file=None, openchat_api_key="", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    graph = build_workflow_graph(settings)
    result = asyncio.run(graph.ainvoke({"operation": "INCIDENT", "incident_id": "EVT001"}))
    assert result["route"] == "HUMAN_REQUIRED"
    assert result["validation"]["status"] == "ESCALATE"
