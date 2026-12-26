"""Tests for admin-only user provisioning, role updates, and signup removal."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import CurrentUser, get_current_user
from setuforge_app.config import Settings
from setuforge_app.repositories import SupabaseRepository


def _client_as(user: CurrentUser) -> TestClient:
    api.app.dependency_overrides[get_current_user] = lambda: user
    return TestClient(api.app)


def test_non_admin_roles_cannot_manage_users():
    """VIEWER, ANALYST, and APPROVER must receive 403 on all /admin/users routes."""

    try:
        for role in ("VIEWER", "ANALYST", "APPROVER"):
            client = _client_as(CurrentUser(user_id=f"u-{role}", email=f"{role.lower()}@example.com", role=role))
            assert client.get("/admin/users").status_code == 403
            assert client.post(
                "/admin/users",
                json={"email": "new@example.com", "password": "password123", "role": "VIEWER"},
            ).status_code == 403
            assert client.put(
                "/admin/users/target-id/role",
                json={"role": "ANALYST"},
            ).status_code == 403
    finally:
        api.app.dependency_overrides.clear()


def test_admin_can_list_and_create_users_for_all_roles(monkeypatch):
    """ADMIN can list users and create accounts for each valid role without exposing passwords."""

    created_calls: list[tuple[str, str, str, bool]] = []

    def fake_list():
        return [
            {
                "user_id": "admin-1",
                "email": "admin@example.com",
                "role": "ADMIN",
                "email_confirmed": True,
                "created_at": "2026-12-25T00:00:00+00:00",
            }
        ]

    def fake_create(email: str, password: str, role: str, email_confirm: bool = True):
        created_calls.append((email, password, role, email_confirm))
        return {
            "user_id": f"new-{role.lower()}",
            "email": email,
            "role": role,
            "email_confirmed": email_confirm,
            "created_at": "2026-12-25T00:00:00+00:00",
        }

    monkeypatch.setattr(api.repository, "list_auth_users", fake_list)
    monkeypatch.setattr(api.repository, "create_auth_user", fake_create)

    try:
        client = _client_as(CurrentUser(user_id="admin-1", email="admin@example.com", role="ADMIN"))
        listing = client.get("/admin/users")
        assert listing.status_code == 200
        assert listing.json()["total"] == 1

        for role in ("ADMIN", "ANALYST", "APPROVER", "VIEWER"):
            password = f"SecretPass-{role}-99"
            response = client.post(
                "/admin/users",
                json={
                    "email": f"{role.lower()}@example.com",
                    "password": password,
                    "role": role,
                    "email_confirm": True,
                },
            )
            assert response.status_code == 200
            body = response.json()
            assert body["item"]["role"] == role
            assert body["item"]["email"] == f"{role.lower()}@example.com"
            assert password not in response.text

        assert [call[2] for call in created_calls] == ["ADMIN", "ANALYST", "APPROVER", "VIEWER"]
    finally:
        api.app.dependency_overrides.clear()


def test_admin_user_validation_rejects_invalid_role_and_short_password():
    """Invalid roles and passwords under 8 characters must fail validation with 422."""

    try:
        client = _client_as(CurrentUser(user_id="admin-1", email="admin@example.com", role="ADMIN"))
        bad_role = client.post(
            "/admin/users",
            json={"email": "user@example.com", "password": "password123", "role": "SUPERUSER"},
        )
        assert bad_role.status_code == 422

        short_pw = client.post(
            "/admin/users",
            json={"email": "user@example.com", "password": "123", "role": "VIEWER"},
        )
        assert short_pw.status_code == 422
    finally:
        api.app.dependency_overrides.clear()


def test_admin_role_update_and_self_demotion_guard(monkeypatch):
    """ADMIN can update another user's role, but cannot demote their own ADMIN role."""

    monkeypatch.setattr(
        api.repository,
        "update_auth_user_role",
        lambda uid, role: {
            "user_id": uid,
            "email": "analyst@example.com",
            "role": role,
            "email_confirmed": True,
            "created_at": "2026-12-25T00:00:00+00:00",
        },
    )

    try:
        client = _client_as(CurrentUser(user_id="admin-1", email="admin@example.com", role="ADMIN"))
        blocked = client.put("/admin/users/admin-1/role", json={"role": "VIEWER"})
        assert blocked.status_code == 400

        updated = client.put("/admin/users/user-2/role", json={"role": "APPROVER"})
        assert updated.status_code == 200
        assert updated.json()["item"]["role"] == "APPROVER"
    finally:
        api.app.dependency_overrides.clear()


def test_repository_create_auth_user_sets_app_metadata_and_requires_service_role():
    """Application roles must be written to app_metadata and require service-role credentials."""

    repo_no_sr = SupabaseRepository(
        Settings(_env_file=None, supabase_url="", supabase_key="", supabase_service_role_key="")
    )
    with pytest.raises(RuntimeError, match="service-role"):
        repo_no_sr.create_auth_user("u@example.com", "password123", "ANALYST")

    captured: dict = {}

    class FakeAdmin:
        def create_user(self, attrs):
            captured.update(attrs)
            return SimpleNamespace(
                user=SimpleNamespace(
                    id="uid-123",
                    email=attrs["email"],
                    app_metadata=attrs["app_metadata"],
                    email_confirmed_at="2026-12-25T00:00:00Z",
                    created_at="2026-12-25T00:00:00Z",
                )
            )

    repo = SupabaseRepository(
        Settings(_env_file=None, supabase_url="", supabase_key="", supabase_service_role_key="fake-sr")
    )
    repo.client = SimpleNamespace(auth=SimpleNamespace(admin=FakeAdmin()))
    created = repo.create_auth_user("analyst@example.com", "password123", "ANALYST", True)
    assert created["role"] == "ANALYST"
    assert captured["app_metadata"] == {"role": "ANALYST"}
    assert "role" not in captured


def test_frontend_removes_signup_and_includes_admin_user_panel():
    """Public signup must be removed from index.html and admin user controls must exist."""

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "signUp(" not in html
    assert "Create account" not in html
    assert "panel.id='userManagementPanel'" in html
    assert 'id="adminUserCreateForm"' in html
    assert "/admin/users" in html


def test_admin_fx_rates_rbac_validation_and_ui_wiring(monkeypatch):
    """ADMIN can list and upsert non-INR FX rates; other roles are blocked and INR is fixed."""

    stored: list[dict] = []
    upsert_args: dict = {}

    class _StubFxQuery:
        def upsert(self, payload, on_conflict=None):
            upsert_args["payload"] = payload
            upsert_args["on_conflict"] = on_conflict
            return self

        def execute(self):
            stored.append(upsert_args["payload"])
            return SimpleNamespace(data=[upsert_args["payload"]])

    class _StubFxClient:
        def table(self, name):
            assert name == "fx_rates"
            return _StubFxQuery()

    repo = SupabaseRepository(Settings(_env_file=None, supabase_url="", supabase_key="", supabase_service_role_key=""))
    repo.client = _StubFxClient()
    monkeypatch.setattr(repo, "select", lambda table, columns="*": list(stored) if table == "fx_rates" else [])
    monkeypatch.setattr(api, "repository", repo)

    api.app.dependency_overrides.clear()
    unauth = TestClient(api.app)
    assert unauth.get("/admin/fx-rates").status_code == 401
    assert unauth.post("/admin/fx-rates", json={"from_currency": "EUR", "rate": 91.25}).status_code == 401

    try:
        for role in ("VIEWER", "ANALYST", "APPROVER"):
            client = _client_as(CurrentUser(user_id=f"u-{role}", email=f"{role.lower()}@example.com", role=role))
            assert client.get("/admin/fx-rates").status_code == 403
            assert client.post("/admin/fx-rates", json={"from_currency": "EUR", "rate": 91.25}).status_code == 403

        admin = _client_as(CurrentUser(user_id="admin-1", email="admin@example.com", role="ADMIN"))
        assert admin.post("/admin/fx-rates", json={"from_currency": "INR", "rate": 1.0}).status_code == 400

        saved = admin.post(
            "/admin/fx-rates",
            json={"from_currency": "eur", "rate": 91.25, "valid_on": "2026-11-02", "source_doc_id": "RBI-REF"},
        )
        assert saved.status_code == 200
        assert saved.json()["item"]["rate_id"] == "FX-EUR-2026-11-02"
        assert upsert_args["on_conflict"] == "rate_id"

        listed = admin.get("/admin/fx-rates")
        assert listed.status_code == 200
        assert listed.json()["items"][0]["rate_id"] == "FX-EUR-2026-11-02"
        assert listed.json()["items"][0]["rate"] == 91.25
    finally:
        api.app.dependency_overrides.clear()

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "fxRatesPanel" in html
    assert "/admin/fx-rates" in html
    assert "saveAdminFxRate(" in html
