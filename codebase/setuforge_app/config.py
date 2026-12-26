"""Typed runtime configuration loaded from environment variables."""

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
ENV_FILE_PATHS = (REPO_ROOT / ".env", Path(".env"))


def env_file_signature() -> tuple[int | None, ...]:
    """Return modification timestamps for watched .env files."""

    return tuple(path.stat().st_mtime_ns if path.exists() else None for path in ENV_FILE_PATHS)


class Settings(BaseSettings):
    """Application settings with safe, explicit defaults for local development."""

    openchat_api_base_url: str = "http://localhost:8001/v1"
    openchat_api_key: str = ""
    openchat_model: str = "openchat"
    supabase_url: str = ""
    supabase_key: str = ""
    supabase_service_role_key: str = ""
    pinecone_api_key: str = ""
    pinecone_index_name: str = "setuforge-evidence"
    pinecone_namespace: str = "setuforge"
    pinecone_cloud: str = "aws"
    pinecone_region: str = "us-east-1"
    pinecone_dimension: int = 256
    documents_path: str = "rag"
    local_sqlite_path: str = "data/setuforge_operations.db"
    business_snapshot_date: str = "2026-11-02"
    extra_cost_authority_inr: float = 600000
    supplier_api_base_url: str = ""
    supplier_read_max_attempts: int = 3
    allowed_notification_recipients: str = ""
    notification_webhook_url: str = ""
    notification_webhook_secret: str = ""
    notification_provider: str = "telegram"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    max_notification_attempts: int = 3
    max_llm_calls: int = 100
    max_demo_spend_inr: float = 500.0

    model_config = SettingsConfigDict(env_file=(str(REPO_ROOT / ".env"), ".env"), extra="ignore")

    @property
    def allowed_recipients(self) -> set[str]:
        """Return the configured allowlist as normalized recipient strings."""

        return {value.strip() for value in self.allowed_notification_recipients.split(",") if value.strip()}

