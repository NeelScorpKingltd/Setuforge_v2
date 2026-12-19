from pathlib import Path


def test_persistence_contract_exists_in_migration():
    """The runtime migration exposes one transaction boundary for plan writes."""

    migration = Path("codebase/migrations/001_runtime.sql").read_text(encoding="utf-8")
    assert "create or replace function persist_plan" in migration
    assert "plan_allocations" in migration
    assert "plan_validations" in migration


def test_approval_contract_has_stale_and_idempotency_guards():
    """Approval cannot silently replay a different or stale plan."""

    migration = Path("codebase/migrations/001_runtime.sql").read_text(encoding="utf-8")
    assert "idempotency key already belongs to another decision" in migration
    assert "stale or already committed plan version" in migration
    assert "current supplier capacity is insufficient" in migration


def test_notification_outbox_has_message_and_retry_state():
    """Approval notifications have enough durable state for replay/retry."""

    migration = Path("codebase/migrations/001_runtime.sql").read_text(encoding="utf-8")
    assert "message text" in migration
    assert "next_attempt_at" in migration
