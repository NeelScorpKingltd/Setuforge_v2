from pathlib import Path

from fastapi import HTTPException
from fastapi.testclient import TestClient
from setuforge_app import api
from setuforge_app.auth import (
    CurrentUser,
    get_current_user,
    normalize_role,
    require_roles,
)


def test_admin_role_is_supported_and_can_cross_protected_boundaries():
    """ADMIN is elevated, while unknown metadata remains a safe viewer."""

    assert normalize_role("ADMIN") == "ADMIN"
    assert normalize_role("unknown") == "VIEWER"
    dependency = require_roles("APPROVER")
    assert dependency(CurrentUser(user_id="admin", role="ADMIN")).role == "ADMIN"
    try:
        dependency(CurrentUser(user_id="viewer", role="VIEWER"))
    except HTTPException as error:
        assert error.status_code == 403
    else:
        raise AssertionError("viewer must not cross approver boundary")


def test_workflow_run_blocks_viewer_and_allows_write_roles(monkeypatch):
    """P0-2: POST /workflow/run must return 403 for VIEWER and 200 for ANALYST/APPROVER/ADMIN."""

    class _FakeWorkflowGraph:
        async def ainvoke(self, state):
            return {
                "route": "HUMAN_REQUIRED",
                "investigation": {},
                "impact": {"affected_orders": [], "shortfall": {}},
                "proposal": {"plan_id": "PLAN-EVT001-V1", "version": 1, "allocations": []},
                "alternatives": [],
                "validation": {"status": "VALID", "risk": "LOW", "errors": [], "warnings": []},
                "answer": "Evaluated.",
            }

    class _FakeRepo:
        client = None

        def incident_statuses(self):
            return {}

    api.app.dependency_overrides.clear()
    client = TestClient(api.app)
    monkeypatch.setattr(api, "assistant_graph", _FakeWorkflowGraph())
    monkeypatch.setattr(api, "repository", _FakeRepo())
    try:
        assert client.post("/workflow/run?incident_id=EVT001").status_code == 401

        api.app.dependency_overrides[get_current_user] = lambda: CurrentUser(
            user_id="v1", email="viewer@example.com", role="VIEWER"
        )
        res_viewer = client.post("/workflow/run?incident_id=EVT001")
        assert res_viewer.status_code == 403

        for role in ("ANALYST", "APPROVER", "ADMIN"):
            api.app.dependency_overrides[get_current_user] = lambda r=role: CurrentUser(
                user_id=f"u-{r}", email=f"{r.lower()}@example.com", role=r
            )
            res = client.post("/workflow/run?incident_id=EVT001")
            assert res.status_code == 200, f"expected 200 for {role}, got {res.status_code}"
    finally:
        api.app.dependency_overrides.clear()

    html = (Path(__file__).resolve().parents[1] / "frontend" / "index.html").read_text(encoding="utf-8")
    assert "canRunWorkflow(" in html
    assert "Read-only (Viewer)" in html
    assert "Read-only viewer role cannot run workflow investigations" in html
