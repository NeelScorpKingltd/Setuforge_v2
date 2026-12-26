"""Tests for the backend /health readiness endpoint and frontend wiring."""

from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient
from setuforge_app import api


def test_health_reports_llm_missing_without_exposing_secrets(monkeypatch):
    """Blank OPENCHAT_API_KEY should report llm_configured=False."""

    monkeypatch.setattr(api.settings, "openchat_api_key", "")
    client = TestClient(api.app)
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["service"] == "setuforge"
    assert isinstance(payload["supabase_configured"], bool)
    assert payload["llm_configured"] is False
    assert payload["llm_model"] == ""


def test_health_reports_llm_configured_without_leaking_key(monkeypatch):
    """Configured OPENCHAT_API_KEY should report readiness without echoing the key."""

    secret = "test-key"
    monkeypatch.setattr(api.settings, "openchat_api_key", secret)
    client = TestClient(api.app)
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["llm_configured"] is True
    assert payload["llm_model"] == api.settings.openchat_model
    assert secret not in response.text


def test_frontend_contains_dynamic_status_indicators():
    """The workspace mockup should poll /health and update status elements."""

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    assert 'id="apiStatus"' in html
    assert 'id="llmStatus"' in html
    assert 'id="liveStatus"' in html
    assert "fetch('/health'" in html


def test_health_reloads_llm_settings_when_env_changes(monkeypatch):
    """Changing .env mtime should refresh api.settings in-place on /health."""

    secret = "reloaded-secret-key"
    monkeypatch.setattr(api.settings, "openchat_api_key", "")
    monkeypatch.setattr(api, "_env_signature", (1, 1))
    monkeypatch.setattr(api, "env_file_signature", lambda: (2, 2))
    monkeypatch.setattr(
        api,
        "Settings",
        lambda: SimpleNamespace(
            openchat_api_base_url="https://api.openai.com/v1",
            openchat_api_key=secret,
            openchat_model="gpt-4o-mini",
        ),
    )

    client = TestClient(api.app)
    response = client.get("/health")
    assert response.status_code == 200
    payload = response.json()
    assert payload["llm_configured"] is True
    assert payload["llm_model"] == "gpt-4o-mini"
    assert api.settings.openchat_api_key == secret
    assert api.settings.openchat_api_base_url == "https://api.openai.com/v1"
    assert secret not in response.text
