from fastapi import HTTPException

from setuforge_app.auth import CurrentUser, normalize_role, require_roles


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
