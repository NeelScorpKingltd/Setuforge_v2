"""Tests for SC13 bounded SupplierReadClient retries and incident usage telemetry."""

import asyncio

import httpx
import pytest
from setuforge_app import graph as graph_mod
from setuforge_app.config import Settings
from setuforge_app.graph import build_workflow_graph
from setuforge_app.supplier_client import SupplierReadClient, SupplierReadError


def test_supplier_client_retries_429_honouring_retry_after():
    """A single 429 with Retry-After=1 retries once, sleeps 1s, and logs both attempts."""

    calls = 0
    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.method == "GET"
        assert request.headers["X-Request-ID"] == "fault-sc13"
        if calls == 1:
            return httpx.Response(
                429,
                json={"error": "simulated_rate_limit", "attempt": 1},
                headers={"Retry-After": "1"},
            )
        return httpx.Response(
            200,
            json={"mode": "LOCAL_FIXTURE", "records": [{"capacity_id": "CAP-S02", "spare_pieces": 2500}]},
        )

    client = SupplierReadClient(
        "http://127.0.0.1:8765",
        max_attempts=3,
        sleep_fn=sleeps.append,
        transport=httpx.MockTransport(handler),
    )
    result = client.get_supplier_capacity("S02", request_id="fault-sc13")
    assert sleeps == [1.0]
    assert len(result.attempts) == 2
    assert [a["http_status"] for a in result.attempts] == [429, 200]
    assert result.mode == "LOCAL_FIXTURE"
    assert result.records[0]["spare_pieces"] == 2500


def test_supplier_client_bounds_persistent_429():
    """Persistent 429 responses stop strictly at max_attempts and attach attempt history."""

    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "rate_limit"}, headers={"Retry-After": "0.5"})

    client = SupplierReadClient(
        "http://127.0.0.1:8765",
        max_attempts=3,
        sleep_fn=sleeps.append,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(SupplierReadError) as exc_info:
        client.get_supplier_capacity("S02", request_id="persist-429")
    assert len(exc_info.value.attempts) == 3
    assert sleeps == [0.5, 0.5]
    assert exc_info.value.http_status == 429


def test_supplier_client_does_not_retry_404():
    """Non-retryable client errors fail on attempt 1 with zero sleep."""

    sleeps: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, json={"error": "unknown_endpoint"})

    client = SupplierReadClient(
        "http://127.0.0.1:8765",
        max_attempts=3,
        sleep_fn=sleeps.append,
        transport=httpx.MockTransport(handler),
    )
    with pytest.raises(SupplierReadError) as exc_info:
        client.get_component_offers("C99")
    assert len(exc_info.value.attempts) == 1
    assert sleeps == []
    assert exc_info.value.http_status == 404


def test_propose_agent_returns_usage_telemetry(monkeypatch):
    """Incident workflow runs must surface LLM usage telemetry from propose_agent."""

    class _FakeRepo:
        client = object()

        def __init__(self, _settings):
            pass

        def select(self, table: str, columns: str = "*"):
            if table == "disruptions":
                return [{"event_id": "EVT001", "policy_id": "POL-NEW"}]
            return []

        def approval_authority(self, fallback: float) -> float:
            return fallback

    class _FakeOps:
        def __init__(self, _repo):
            pass

        def affected_components(self, _e):
            return ["C01"]

        def open_order_requirements(self, _c):
            return [{
                "order_id": "O1", "plant_id": "PL01", "component_id": "C01",
                "due_date": "2026-11-25", "production_days": 3, "required_pieces": 500,
                "customer_priority": "CRITICAL", "status": "OPEN",
            }]

        def inventory(self, _c):
            return []

        def confirmed_inbound(self, _c):
            return []

        def candidate_offers(self, _e, _c, _snap="2026-11-02"):
            return [{
                "offer_id": "OF1", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01",
                "mode": "REGULAR", "currency": "INR", "price_per_quote_unit": 100.0,
                "pieces_per_quote_unit": 1, "freight_per_piece_inr": 10.0, "moq_pieces": 100,
                "order_multiple_pieces": 100, "offer_cap_pieces": 1000, "supplier_capacity_pieces": 1000,
                "supplier_active": 1, "qualification_valid": 1, "valid_until": "2026-11-30",
                "expected_arrival_date": "2026-11-10", "import_date": "2026-11-10",
                "fx_rate": 1.0, "tariff_rate": 0.0, "capacity_as_of": "2026-11-02T08:00:00+05:30",
            }]

    async def _fake_complete_with_usage(self, sys_p, user_p, history=None):
        return (
            "Recommended plan: PLAN-EVT001-V1\nWhy: Single valid offer.\nTrade-off: None.",
            {"input_tokens": 110, "output_tokens": 22, "cached_tokens": 0, "latency_ms": 140, "estimated_cost_inr": 0.0025},
        )

    monkeypatch.setattr(graph_mod, "SupabaseRepository", _FakeRepo)
    monkeypatch.setattr(graph_mod, "SupabaseOperationsRepository", _FakeOps)
    monkeypatch.setattr(graph_mod.OpenChatClient, "complete_with_usage", _fake_complete_with_usage)

    settings = Settings(_env_file=None, openchat_api_key="test", supabase_url="", supabase_key="", supabase_service_role_key="", pinecone_api_key="")
    result = asyncio.run(build_workflow_graph(settings).ainvoke({"operation": "INCIDENT", "incident_id": "EVT001"}))
    assert result["usage"]["input_tokens"] == 110
    assert result["usage"]["output_tokens"] == 22
    assert result["usage"]["latency_ms"] == 140
    assert result["usage"]["estimated_cost_inr"] == 0.0025
