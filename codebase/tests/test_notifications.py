import asyncio
import hashlib
import hmac
from types import SimpleNamespace

from setuforge_app import notifications as notif_mod
from setuforge_app.config import Settings
from setuforge_app.llm import OpenChatClient
from setuforge_app.notifications import (
    WebhookNotificationSender,
    build_outbox_requests,
    is_placeholder_recipient,
)


def test_notifications_are_allowlisted_and_idempotent():
    requests = build_outbox_requests("PLAN-1", "approved", "ops@example.com, ops@example.com, finance@example.com")
    assert [item.recipient for item in requests] == ["finance@example.com", "ops@example.com"]
    assert requests[0].idempotency_key == "PLAN-1:finance@example.com"


def test_placeholder_test_recipients_are_blocked():
    assert is_placeholder_recipient("ops@supplier.test") is True
    assert is_placeholder_recipient("https://webhook.internal.test/notify") is True
    assert is_placeholder_recipient("ops@example.com") is False
    requests = build_outbox_requests("PLAN-1", "approved", "ops@example.test, finance@example.com")
    assert [item.recipient for item in requests] == ["finance@example.com"]


def test_webhook_sender_attaches_bearer_and_hmac_headers(monkeypatch):
    captured: dict = {}

    def _fake_post(url, content, headers, timeout):
        captured["url"] = url
        captured["content"] = content
        captured["headers"] = headers
        return SimpleNamespace(headers={"X-Request-ID": "req-1"}, raise_for_status=lambda: None)

    monkeypatch.setattr(notif_mod.httpx, "post", _fake_post)
    sender = WebhookNotificationSender("https://hooks.example.com/alert", secret="top-secret")
    req_id = sender.send("ops@example.com", "approved", "k-1")
    assert req_id == "req-1"
    expected_sig = hmac.new(b"top-secret", captured["content"], hashlib.sha256).hexdigest()
    assert captured["headers"]["Authorization"] == "Bearer top-secret"
    assert captured["headers"]["X-SetuForge-Signature"] == f"sha256={expected_sig}"
    assert captured["headers"]["Idempotency-Key"] == "k-1"


def test_llm_budget_guard_caps_calls_and_spend():
    settings = Settings(
        _env_file=None,
        openchat_api_key="fake-key",
        max_llm_calls=1,
        max_demo_spend_inr=500.0,
    )
    client = OpenChatClient(settings)
    client.calls_used = 1
    text, usage = asyncio.run(client.complete_with_usage("sys", "user"))
    assert "budget cap" in text.lower()
    assert usage["input_tokens"] == 0

    calls, _ = asyncio.run(client.plan_tool_calls("sys", "user", [{"type": "function"}]))
    assert calls == []

    spend_client = OpenChatClient(
        Settings(_env_file=None, openchat_api_key="fake-key", max_llm_calls=50, max_demo_spend_inr=0.001)
    )
    spend_client.spend_inr_used = 0.002
    text2, _ = asyncio.run(spend_client.complete_with_usage("sys", "user"))
    assert "budget cap" in text2.lower()
