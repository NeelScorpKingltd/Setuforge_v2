"""OpenChat-compatible client.

The client expects an OpenAI-compatible ``/chat/completions`` endpoint. This
keeps the application independent of a specific hosted OpenChat deployment.
"""

import httpx
import logging

from .config import Settings

logger = logging.getLogger(__name__)


class OpenChatClient:
    """Minimal async client for grounded answer generation."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Generate one answer while preserving a strict evidence boundary."""

        if not self.settings.openchat_api_key:
            logger.warning("llm_not_configured model=%s", self.settings.openchat_model)
            return "LLM is not configured. The structured evidence is available, but no generated explanation was requested."
        url = self.settings.openchat_api_base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.settings.openchat_model,
            "temperature": 0,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        headers = {"Authorization": f"Bearer {self.settings.openchat_api_key}"}
        async with httpx.AsyncClient(timeout=30) as client:
            try:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
            except Exception:
                logger.exception("llm_request_failed provider_url=%s model=%s", self.settings.openchat_api_base_url, self.settings.openchat_model)
                raise
        logger.info("llm_request_succeeded model=%s", self.settings.openchat_model)
        return data["choices"][0]["message"]["content"]

