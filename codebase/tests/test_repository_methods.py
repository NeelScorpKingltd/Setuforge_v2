"""Regression checks for the live Supabase repository surface."""

from setuforge_app.repositories import SupabaseRepository


def test_supabase_repository_exposes_live_dashboard_and_assistant_methods() -> None:
    """The API must not accidentally resolve these methods on the SQLite adapter."""

    for method_name in ("count", "select_where", "conversations", "messages", "persist_plan", "approve_plan", "enqueue_notifications", "start_workflow_run", "append_workflow_trace", "finish_workflow_run"):
        assert hasattr(SupabaseRepository, method_name)
