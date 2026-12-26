"""OpenChat-compatible client.

The client expects an OpenAI-compatible ``/chat/completions`` endpoint. This
keeps the application independent of a specific hosted OpenChat deployment.
"""

import json
import logging
import time
from typing import Any

import httpx

from .config import Settings

logger = logging.getLogger(__name__)

# Conservative gpt-4o-mini list pricing converted to INR at ~84 INR/USD.
_INPUT_INR_PER_1M = 0.15 * 84.0
_OUTPUT_INR_PER_1M = 0.60 * 84.0
_MAX_HISTORY_TURNS = 6
_MAX_HISTORY_ASSISTANT_CHARS = 500
_MAX_PLANNED_TOOL_CALLS = 4


def _zero_usage() -> dict[str, Any]:
    return {
        "input_tokens": 0,
        "output_tokens": 0,
        "cached_tokens": 0,
        "latency_ms": 0,
        "estimated_cost_inr": 0.0,
    }


def merge_usage(*usages: dict[str, Any] | None) -> dict[str, Any]:
    """Sum token, latency, and estimated-cost telemetry across LLM calls."""

    total = _zero_usage()
    for item in usages:
        if not item:
            continue
        total["input_tokens"] += int(item.get("input_tokens") or 0)
        total["output_tokens"] += int(item.get("output_tokens") or 0)
        total["cached_tokens"] += int(item.get("cached_tokens") or 0)
        total["latency_ms"] += int(item.get("latency_ms") or 0)
        total["estimated_cost_inr"] = round(
            total["estimated_cost_inr"] + float(item.get("estimated_cost_inr") or 0.0),
            6,
        )
    return total


def _estimate_usage(data: dict[str, Any], elapsed_ms: int) -> dict[str, Any]:
    raw = data.get("usage") or {}
    in_tok = int(raw.get("prompt_tokens") or 0)
    out_tok = int(raw.get("completion_tokens") or 0)
    cached_tok = int((raw.get("prompt_tokens_details") or {}).get("cached_tokens") or 0)
    cost_inr = (in_tok * _INPUT_INR_PER_1M + out_tok * _OUTPUT_INR_PER_1M) / 1_000_000.0
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cached_tokens": cached_tok,
        "latency_ms": max(int(elapsed_ms), 0),
        "estimated_cost_inr": round(cost_inr, 6),
    }


def _build_messages(
    system_prompt: str,
    user_prompt: str,
    history: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    messages: list[dict[str, str]] = [{"role": "system", "content": system_prompt}]
    if history:
        trimmed = history[-_MAX_HISTORY_TURNS:]
        for idx, turn in enumerate(trimmed):
            role = str(turn.get("role") or "").lower()
            if role not in {"user", "assistant"}:
                continue
            content = str(turn.get("content") or "").strip()
            if not content:
                continue
            if role == "assistant" and idx < len(trimmed) - 2 and len(content) > _MAX_HISTORY_ASSISTANT_CHARS:
                content = content[:_MAX_HISTORY_ASSISTANT_CHARS] + "…"
            messages.append({"role": role, "content": content})
    messages.append({"role": "user", "content": user_prompt})
    return messages


class OpenChatClient:
    """Minimal async client for grounded answer generation and tool routing."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.calls_used = 0
        self.spend_inr_used = 0.0

    def _budget_exceeded(self) -> bool:
        return (
            self.calls_used >= int(self.settings.max_llm_calls)
            or self.spend_inr_used >= float(self.settings.max_demo_spend_inr)
        )

    async def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Generate one answer while preserving a strict evidence boundary."""

        text, _usage = await self.complete_with_usage(system_prompt, user_prompt)
        return text

    async def complete_with_usage(
        self,
        system_prompt: str,
        user_prompt: str,
        history: list[dict[str, str]] | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """Generate one answer and return ``(content, usage_metrics)``."""

        if not self.settings.openchat_api_key:
            logger.warning("llm_not_configured model=%s", self.settings.openchat_model)
            return (
                "LLM is not configured. The structured evidence is available, but no generated explanation was requested.",
                _zero_usage(),
            )
        if self._budget_exceeded():
            logger.warning(
                "llm_budget_exceeded calls=%s/%s spend_inr=%.4f/%.2f",
                self.calls_used,
                self.settings.max_llm_calls,
                self.spend_inr_used,
                self.settings.max_demo_spend_inr,
            )
            return (
                "LLM budget cap reached. Returning deterministic structured evidence without calling the external model.",
                _zero_usage(),
            )
        self.calls_used += 1
        url = self.settings.openchat_api_base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.settings.openchat_model,
            "temperature": 0,
            "messages": _build_messages(system_prompt, user_prompt, history),
        }
        headers = {"Authorization": f"Bearer {self.settings.openchat_api_key}"}
        started = time.perf_counter()
        async with httpx.AsyncClient(timeout=30) as client:
            try:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
            except Exception:
                logger.exception(
                    "llm_request_failed provider_url=%s model=%s",
                    self.settings.openchat_api_base_url,
                    self.settings.openchat_model,
                )
                raise
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        usage = _estimate_usage(data, elapsed_ms)
        self.spend_inr_used = round(self.spend_inr_used + float(usage["estimated_cost_inr"]), 6)
        logger.info(
            "llm_request_succeeded model=%s in_tok=%s out_tok=%s latency_ms=%s",
            self.settings.openchat_model,
            usage["input_tokens"],
            usage["output_tokens"],
            usage["latency_ms"],
        )
        return data["choices"][0]["message"]["content"], usage

    async def plan_tool_calls(
        self,
        system_prompt: str,
        user_prompt: str,
        tools: list[dict[str, Any]],
        history: list[dict[str, str]] | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Ask the LLM to select up to 4 typed, read-only tool calls.

        Returns ``([], zero_usage)`` safely when no key is configured or if the
        provider rejects/fails tool calling so the deterministic fallback runs.
        """

        if not self.settings.openchat_api_key or not tools:
            return [], _zero_usage()
        if self._budget_exceeded():
            logger.warning(
                "llm_budget_exceeded calls=%s/%s spend_inr=%.4f/%.2f fallback=deterministic",
                self.calls_used,
                self.settings.max_llm_calls,
                self.spend_inr_used,
                self.settings.max_demo_spend_inr,
            )
            return [], _zero_usage()
        self.calls_used += 1
        url = self.settings.openchat_api_base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": self.settings.openchat_model,
            "temperature": 0,
            "messages": _build_messages(system_prompt, user_prompt, history),
            "tools": tools,
            "tool_choice": "auto",
        }
        headers = {"Authorization": f"Bearer {self.settings.openchat_api_key}"}
        started = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=20) as client:
                response = await client.post(url, json=payload, headers=headers)
                response.raise_for_status()
                data = response.json()
        except Exception:
            logger.warning(
                "llm_tool_plan_failed model=%s fallback=deterministic",
                self.settings.openchat_model,
            )
            return [], _zero_usage()

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        usage = _estimate_usage(data, elapsed_ms)
        self.spend_inr_used = round(self.spend_inr_used + float(usage["estimated_cost_inr"]), 6)
        message = (data.get("choices") or [{}])[0].get("message") or {}
        raw_calls = message.get("tool_calls") or []
        planned: list[dict[str, Any]] = []
        for call in raw_calls[:_MAX_PLANNED_TOOL_CALLS]:
            fn = call.get("function") or {}
            name = str(fn.get("name") or "").strip()
            if not name:
                continue
            raw_args = fn.get("arguments") or "{}"
            try:
                args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
            except (TypeError, ValueError):
                args = {}
            if not isinstance(args, dict):
                args = {}
            planned.append({"name": name, "arguments": args})
        logger.info(
            "llm_tool_plan_succeeded model=%s calls=%s latency_ms=%s",
            self.settings.openchat_model,
            [c["name"] for c in planned],
            usage["latency_ms"],
        )
        return planned, usage
