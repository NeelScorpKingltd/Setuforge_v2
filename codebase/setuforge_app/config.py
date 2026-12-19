"""Typed runtime configuration loaded from environment variables."""

from pydantic_settings import BaseSettings, SettingsConfigDict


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
    allowed_notification_recipients: str = ""
    notification_webhook_url: str = ""
    notification_provider: str = "telegram"
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @property
    def allowed_recipients(self) -> set[str]:
        """Return the configured allowlist as normalized recipient strings."""

        return {value.strip() for value in self.allowed_notification_recipients.split(",") if value.strip()}

