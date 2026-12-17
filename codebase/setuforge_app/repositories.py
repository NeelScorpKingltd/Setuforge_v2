"""External data adapters for Supabase Postgres and Pinecone evidence search."""

from typing import Any

from .config import Settings


class SupabaseRepository:
    """Small repository wrapper; SQL/business rules stay outside this adapter."""

    def __init__(self, settings: Settings) -> None:
        self.client = None
        key = settings.supabase_service_role_key or settings.supabase_key
        if settings.supabase_url and key:
            from supabase import create_client

            self.client = create_client(settings.supabase_url, key)

    def select(self, table: str, columns: str = "*") -> list[dict[str, Any]]:
        """Read rows from a table; fail clearly when Supabase is not configured."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table(table).select(columns).execute()
        return response.data or []

    def count(self, table: str, filters: dict[str, Any] | None = None) -> int:
        """Return a server-side row count without downloading the table."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        query = self.client.table(table).select("*", count="exact", head=True)
        for column, value in (filters or {}).items():
            query = query.eq(column, value)
        response = query.execute()
        return int(response.count or 0)

    def select_where(self, table: str, columns: str, filters: dict[str, Any] | None = None, limit: int = 25) -> list[dict[str, Any]]:
        """Read a bounded set of rows for the live operations screens."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        query = self.client.table(table).select(columns)
        for column, value in (filters or {}).items():
            query = query.eq(column, value)
        response = query.limit(limit).execute()
        return response.data or []

    def create_conversation(self, user_id: str, title: str) -> dict[str, Any]:
        """Create an owned assistant conversation."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_conversations").insert({"user_id": user_id, "title": title}).execute()
        return (response.data or [{}])[0]

    def add_message(self, conversation_id: str, user_id: str, role: str, content: str, evidence: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Persist one user or assistant message under its owner."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_messages").insert({
            "conversation_id": conversation_id,
            "user_id": user_id,
            "role": role,
            "content": content,
            "evidence": evidence or [],
        }).execute()
        return (response.data or [{}])[0]

    def conversations(self, user_id: str) -> list[dict[str, Any]]:
        """List only conversations belonging to the authenticated user."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_conversations").select("*").eq("user_id", user_id).order("updated_at", desc=True).execute()
        return response.data or []

    def messages(self, conversation_id: str, user_id: str) -> list[dict[str, Any]]:
        """Read messages only when the conversation belongs to the caller."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured")
        response = self.client.table("assistant_messages").select("*").eq("conversation_id", conversation_id).eq("user_id", user_id).order("created_at").execute()
        return response.data or []


class PineconeEvidenceStore:
    """Retriever boundary for document snippets used by the assistant."""

    def __init__(self, settings: Settings) -> None:
        self.index = None
        self.namespace = settings.pinecone_namespace
        if settings.pinecone_api_key:
            from pinecone import Pinecone

            self.index = Pinecone(api_key=settings.pinecone_api_key).Index(settings.pinecone_index_name)

    def search(self, vector: list[float], top_k: int = 5) -> list[dict[str, Any]]:
        """Return metadata for the most relevant indexed evidence snippets."""

        if self.index is None:
            return []
        result = self.index.query(vector=vector, top_k=top_k, include_metadata=True, namespace=self.namespace)
        return [match.to_dict() for match in result.matches]

