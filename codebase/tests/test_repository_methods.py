"""Regression checks for the live Supabase repository surface."""

import asyncio
from types import SimpleNamespace

from setuforge_app.config import Settings
from setuforge_app.repositories import (
    SQLiteOperationsRepository,
    SupabaseOperationsRepository,
    SupabaseRepository,
)


class _StubQuery:
    def __init__(self, calls: list[dict], rows: list[dict] | None = None) -> None:
        self._calls = calls
        self._rows = rows or []
        self._record: dict = {}

    def select(self, columns: str):
        self._record["select"] = columns
        return self

    def in_(self, column: str, values: list[str]):
        self._record["in"] = (column, values)
        return self

    def lte(self, column: str, value: str):
        self._record["lte"] = (column, value)
        return self

    def order(self, column: str):
        self._record["order"] = column
        return self

    def limit(self, count: int):
        self._record["limit"] = count
        return self

    def update(self, payload: dict):
        self._record["update"] = payload
        return self

    def eq(self, column: str, value):
        self._record["eq"] = (column, value)
        return self

    def execute(self):
        self._calls.append(self._record)
        return SimpleNamespace(data=self._rows)


class _StubClient:
    def __init__(self, rows: list[dict] | None = None) -> None:
        self.calls: list[dict] = []
        self._rows = rows or []

    def table(self, name: str) -> _StubQuery:
        query = _StubQuery(self.calls, self._rows)
        query._record["table"] = name
        return query


def test_supabase_repository_exposes_live_dashboard_and_assistant_methods() -> None:
    """The API must not accidentally resolve these methods on the SQLite adapter."""

    for method_name in (
        "count",
        "select_where",
        "conversations",
        "messages",
        "persist_plan",
        "approve_plan",
        "enqueue_notifications",
        "pending_notifications",
        "mark_notification_sent",
        "mark_notification_retry",
        "mark_notification_failed",
        "start_workflow_run",
        "append_workflow_trace",
        "finish_workflow_run",
    ):
        assert hasattr(SupabaseRepository, method_name)

    for method_name in (
        "pending_notifications",
        "mark_notification_sent",
        "mark_notification_retry",
        "mark_notification_failed",
        "enqueue_notifications",
        "approve_plan",
        "persist_plan",
    ):
        assert not hasattr(SQLiteOperationsRepository, method_name)


def test_supabase_repository_notification_methods_update_timestamps() -> None:
    """Every notification transition must write updated_at so retry ordering stays fair."""

    repo = SupabaseRepository(Settings(supabase_url="", supabase_service_role_key=""))
    stub = _StubClient(rows=[{"notification_id": 7, "status": "PENDING"}])
    repo.client = stub

    assert repo.pending_notifications(limit=10) == [{"notification_id": 7, "status": "PENDING"}]
    assert stub.calls[0]["table"] == "notifications"
    assert stub.calls[0]["in"] == ("status", ["PENDING", "RETRY"])
    assert stub.calls[0]["order"] == "updated_at"
    assert stub.calls[0]["limit"] == 10

    repo.mark_notification_sent(7, "msg-123")
    sent_payload = stub.calls[1]["update"]
    assert sent_payload["status"] == "ACCEPTED"
    assert sent_payload["provider_request_id"] == "msg-123"
    assert "provider_accepted_at" in sent_payload
    assert "updated_at" in sent_payload
    assert stub.calls[1]["eq"] == ("notification_id", 7)

    repo.mark_notification_retry(7, "timeout", 1, 5)
    retry_payload = stub.calls[2]["update"]
    assert retry_payload["status"] == "RETRY"
    assert retry_payload["last_error"] == "timeout"
    assert retry_payload["attempts"] == 1
    assert "next_attempt_at" in retry_payload
    assert "updated_at" in retry_payload

    repo.mark_notification_failed(7, "bad chat id", 3)
    failed_payload = stub.calls[3]["update"]
    assert failed_payload["status"] == "FAILED"
    assert failed_payload["last_error"] == "bad chat id"
    assert failed_payload["attempts"] == 3
    assert "updated_at" in failed_payload

    repo.mark_notification_delivered(7)
    delivered_payload = stub.calls[4]["update"]
    assert delivered_payload["status"] == "DELIVERED"
    assert "delivered_at" in delivered_payload
    assert "updated_at" in delivered_payload

    repo.mark_notification_acknowledged(7)
    ack_payload = stub.calls[5]["update"]
    assert ack_payload["status"] == "ACKNOWLEDGED"
    assert "acknowledged_at" in ack_payload
    assert "updated_at" in ack_payload


def _make_mutable_ops_repo():
    tables = {
        "disruptions": [{"event_id": "EVT001", "policy_id": "POL-NEW"}],
        "tariff_policies": [],
        "components": [{"component_id": "C01", "hs_code": "8542"}],
        "suppliers": [{"supplier_id": "S01", "country_code": "CN", "active": 1}],
        "products": [{"product_id": "P1"}],
        "plants": [{"plant_id": "PL01", "production_days": 3}],
        "customers": [{"customer_id": "CU1", "priority": "CRITICAL"}],
        "bom": [{"product_id": "P1", "component_id": "C01", "pieces_per_product": 1}],
        "sales_orders": [
            {"order_id": "O1", "plant_id": "PL01", "customer_id": "CU1", "due_date": "2026-11-25", "status": "OPEN"}
        ],
        "sales_order_lines": [{"order_id": "O1", "product_id": "P1", "quantity": 100}],
        "qualifications": [
            {"supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "status": "APPROVED", "valid_from": "2026-01-01", "valid_until": "2026-12-31"}
        ],
        "supplier_capacity": [
            {"supplier_id": "S01", "window_start": "2026-11-01", "window_end": "2026-11-30", "spare_pieces": 2000}
        ],
        "fx_rates": [{"from_currency": "INR", "to_currency": "INR", "rate": 1.0, "valid_on": "2026-11-02"}],
        "supplier_offers": [
            {"offer_id": "OF001", "supplier_id": "S01", "component_id": "C01", "plant_id": "PL01", "currency": "INR", "price_per_quote_unit": 500.0, "expected_arrival_date": "2026-11-18"}
        ],
    }
    select_counts: dict[str, int] = {}

    class _MutableRepo:
        def select(self, table: str, columns: str = "*"):
            select_counts[table] = select_counts.get(table, 0) + 1
            return [dict(row) for row in tables.get(table, [])]

    return SupabaseOperationsRepository(_MutableRepo()), tables, select_counts


def test_supabase_operations_repository_reads_fresh_between_requests() -> None:
    """Changes in Supabase must be visible on the next call/request without restarting."""

    ops, tables, counts = _make_mutable_ops_repo()

    assert ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"] == 2000
    assert len(ops.open_order_requirements(["C01"])) == 1

    tables["supplier_capacity"][0]["spare_pieces"] = 1200
    tables["sales_orders"][0]["status"] = "CANCELLED"
    assert ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"] == 1200
    assert ops.open_order_requirements(["C01"]) == []

    counts.clear()
    with ops.request_cache():
        assert ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"] == 1200
        assert ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"] == 1200
        assert counts["supplier_capacity"] == 1

    tables["supplier_capacity"][0]["spare_pieces"] = 800
    with ops.request_cache():
        assert ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"] == 800
        assert counts["supplier_capacity"] == 2


def test_supabase_operations_repository_request_cache_isolates_concurrent_tasks() -> None:
    """Concurrent async requests must not share or clobber each other's cached tables."""

    ops, tables, _ = _make_mutable_ops_repo()
    first_loaded = asyncio.Event()
    second_loaded = asyncio.Event()

    async def _req_one() -> tuple[int, int]:
        with ops.request_cache():
            before = ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"]
            first_loaded.set()
            await second_loaded.wait()
            after = ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"]
            return before, after

    async def _req_two() -> tuple[int, int]:
        await first_loaded.wait()
        tables["supplier_capacity"][0]["spare_pieces"] = 900
        with ops.request_cache():
            before = ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"]
            second_loaded.set()
            await asyncio.sleep(0)
            after = ops.candidate_offers("EVT001", ["C01"])[0]["supplier_capacity_pieces"]
            return before, after

    async def _run() -> list[tuple[int, int]]:
        return list(await asyncio.gather(_req_one(), _req_two()))

    assert asyncio.run(_run()) == [(2000, 2000), (900, 900)]
