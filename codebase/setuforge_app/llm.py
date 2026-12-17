"""OpenChat-compatible client.

The client expects an OpenAI-compatible ``/chat/completions`` endpoint. This
keeps the application independent of a specific hosted OpenChat deployment.
"""

import httpx

from .config import Settings


class OpenChatClient:
    """Minimal async client for grounded answer generation."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Generate one answer while preserving a strict evidence boundary."""

        if not self.settings.openchat_api_key:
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
            response = await client.post(url, json=payload, headers=headers)
            response.raise_for_status()
            data = response.json()
        return data["choices"][0]["message"]["content"]

