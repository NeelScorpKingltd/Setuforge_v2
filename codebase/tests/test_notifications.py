from setuforge_app.notifications import build_outbox_requests


def test_notifications_are_allowlisted_and_idempotent():
    requests = build_outbox_requests("PLAN-1", "approved", "ops@example.com, ops@example.com, finance@example.com")
    assert [item.recipient for item in requests] == ["finance@example.com", "ops@example.com"]
    assert requests[0].idempotency_key == "PLAN-1:finance@example.com"
