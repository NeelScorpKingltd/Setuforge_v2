from types import SimpleNamespace

from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import CurrentUser, get_current_user
from setuforge_app.config import Settings
from setuforge_app.notifications import (
    NotificationWorker,
    TelegramNotificationSender,
    WebhookNotificationSender,
)
from setuforge_app.repositories import SupabaseRepository


class FakeRepository:
    def __init__(self):
        self.rows = [{"notification_id": 1, "recipient": "ops@example.com", "message": "approved", "idempotency_key": "k1", "attempts": 0}]
        self.events = []

    def pending_notifications(self, limit): return self.rows
    def mark_notification_sent(self, notification_id, provider_id): self.events.append(("SENT", notification_id, provider_id))
    def mark_notification_retry(self, notification_id, error, attempts, delay_seconds): self.events.append(("RETRY", attempts, delay_seconds))
    def mark_notification_failed(self, notification_id, error, attempts): self.events.append(("FAILED", attempts))


class FailingSender:
    def send(self, recipient, message, idempotency_key): raise RuntimeError("temporary")


def test_worker_retries_then_marks_terminal_failure():
    repository = FakeRepository()
    worker = NotificationWorker(repository, FailingSender(), max_attempts=2)
    assert worker.run_once() == {"accepted": 0, "sent": 0, "retried": 1, "failed": 0}
    repository.rows[0]["attempts"] = 1
    assert worker.run_once() == {"accepted": 0, "sent": 0, "retried": 0, "failed": 1}
    assert repository.events == [("RETRY", 1, 1), ("FAILED", 2)]


def test_worker_blocks_placeholder_test_recipient():
    repository = FakeRepository()
    repository.rows[0]["recipient"] = "ops@example.test"
    worker = NotificationWorker(repository, FailingSender(), max_attempts=3)
    assert worker.run_once() == {"accepted": 0, "sent": 0, "retried": 0, "failed": 1}
    assert repository.events == [("FAILED", 1)]


class _StubNotificationsQuery:
    def __init__(self, client: "_StubNotificationsClient") -> None:
        self._client = client
        self._update_payload = None
        self._eq_filter = None

    def select(self, columns: str):
        return self

    def in_(self, column: str, values: list[str]):
        return self

    def lte(self, column: str, value: str):
        return self

    def order(self, column: str):
        return self

    def limit(self, count: int):
        return self

    def update(self, payload: dict):
        self._update_payload = payload
        return self

    def eq(self, column: str, value):
        self._eq_filter = (column, value)
        return self

    def execute(self):
        if self._update_payload is not None:
            self._client.updates.append((self._eq_filter, self._update_payload))
            return SimpleNamespace(data=[])
        return SimpleNamespace(data=list(self._client.rows))


class _StubNotificationsClient:
    def __init__(self, rows: list[dict]) -> None:
        self.rows = rows
        self.updates: list[tuple] = []

    def table(self, name: str) -> _StubNotificationsQuery:
        assert name == "notifications"
        return _StubNotificationsQuery(self)


def test_process_notifications_endpoint_uses_supabase_repository(monkeypatch):
    """P0-1: POST /notifications/process must work end-to-end with SupabaseRepository."""

    repo = SupabaseRepository(Settings(supabase_url="", supabase_service_role_key=""))
    stub = _StubNotificationsClient(
        [
            {
                "notification_id": 42,
                "recipient": "123456",
                "message": "Plan approved",
                "idempotency_key": "PLAN-1:123456",
                "attempts": 0,
            }
        ]
    )
    repo.client = stub
    monkeypatch.setattr(api, "repository", repo)
    monkeypatch.setattr(TelegramNotificationSender, "send", lambda self, r, m, k: "tg-99")
    monkeypatch.setattr(WebhookNotificationSender, "send", lambda self, r, m, k: "wh-99")

    api.app.dependency_overrides.clear()
    client = TestClient(api.app)
    try:
        for role in ("VIEWER", "ANALYST"):
            api.app.dependency_overrides[get_current_user] = lambda r=role: CurrentUser(
                user_id=f"u-{r}", email=f"{r.lower()}@example.com", role=r
            )
            assert client.post("/notifications/process").status_code == 403

        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="ap1", email="approver@example.com", role="APPROVER"
        )
        res_ok = client.post("/notifications/process")
        assert res_ok.status_code == 200
        assert res_ok.json() == {"accepted": 1, "sent": 1, "retried": 0, "failed": 0}
        assert stub.updates[0][0] == ("notification_id", 42)
        assert stub.updates[0][1]["status"] == "ACCEPTED"
        assert stub.updates[0][1]["provider_request_id"] == "tg-99"
        assert "provider_accepted_at" in stub.updates[0][1]
        assert "updated_at" in stub.updates[0][1]

        def _fail(self, r, m, k):
            raise RuntimeError("provider down")

        monkeypatch.setattr(TelegramNotificationSender, "send", _fail)
        monkeypatch.setattr(WebhookNotificationSender, "send", _fail)
        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="ad1", email="admin@example.com", role="ADMIN"
        )
        res_retry = client.post("/notifications/process")
        assert res_retry.status_code == 200
        assert res_retry.json() == {"accepted": 0, "sent": 0, "retried": 1, "failed": 0}
        retry_payload = stub.updates[1][1]
        assert retry_payload["status"] == "RETRY"
        assert retry_payload["attempts"] == 1
        assert retry_payload["last_error"] == "provider down"
        assert "next_attempt_at" in retry_payload
        assert "updated_at" in retry_payload

        res_del = client.post("/notifications/42/status", json={"status": "DELIVERED"})
        assert res_del.status_code == 200
        assert stub.updates[2][1]["status"] == "DELIVERED"
        assert "delivered_at" in stub.updates[2][1]

        res_ack = client.post("/notifications/42/status", json={"status": "ACKNOWLEDGED"})
        assert res_ack.status_code == 200
        assert stub.updates[3][1]["status"] == "ACKNOWLEDGED"
        assert "acknowledged_at" in stub.updates[3][1]

        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="v1", email="viewer@example.com", role="VIEWER"
        )
        assert client.post("/notifications/42/status", json={"status": "ACKNOWLEDGED"}).status_code == 403
    finally:
        api.app.dependency_overrides.clear()
