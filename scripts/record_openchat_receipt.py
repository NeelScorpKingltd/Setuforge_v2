"""Call the configured OpenAI-compatible model and write redacted evidence.

The receipt records provider/model, latency, token usage and an estimated cost
when the provider returns usage metadata. API keys and generated text are never
written to the evidence directory.
"""

import json
import time
from datetime import datetime, timezone
from pathlib import Path

import httpx

import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codebase"))

from setuforge_app.config import Settings


def main() -> None:
    """Make a small grounded completion request and persist redacted metadata."""

    root = Path(__file__).resolve().parents[1]
    settings = Settings()
    started_at = datetime.now(timezone.utc)
    started = time.perf_counter()
    receipt = {
        "provider": "OpenAI-compatible OpenChat endpoint",
        "operation": "chat.completions",
        "observed_at_utc": started_at.isoformat(),
        "model": settings.openchat_model,
        "endpoint_host": settings.openchat_api_base_url.split("//")[-1].split("/")[0],
        "api_key_redacted": True,
    }
    try:
        response = httpx.post(
            settings.openchat_api_base_url.rstrip("/") + "/chat/completions",
            headers={"Authorization": f"Bearer {settings.openchat_api_key}"},
            json={
                "model": settings.openchat_model,
                "temperature": 0,
                "max_tokens": 32,
                "messages": [
                    {"role": "system", "content": "Answer in one short sentence."},
                    {"role": "user", "content": "What is the purpose of evidence grounding?"},
                ],
            },
            timeout=60,
        )
        elapsed_ms = round((time.perf_counter() - started) * 1000, 2)
        data = response.json()
        usage = data.get("usage") or {}
        prompt_tokens = usage.get("prompt_tokens")
        completion_tokens = usage.get("completion_tokens")
        total_tokens = usage.get("total_tokens")
        estimated_cost_usd = None
        if prompt_tokens is not None and completion_tokens is not None:
            # GPT-4o-mini published list prices; retained as an explicit estimate.
            estimated_cost_usd = round(
                (prompt_tokens * 0.15 + completion_tokens * 0.60) / 1_000_000,
                8,
            )
        receipt.update(
            {
                "http_status": response.status_code,
                "provider_ok": response.is_success and bool(data.get("choices")),
                "latency_ms": elapsed_ms,
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "completion_tokens": completion_tokens,
                    "total_tokens": total_tokens,
                },
                "estimated_cost_usd": estimated_cost_usd,
                "pricing_basis": "GPT-4o-mini list-price estimate; provider billing remains authoritative",
                "outcome": "ACCEPTED" if response.is_success and data.get("choices") else "REJECTED",
                "error": data.get("error"),
            }
        )
    except Exception as exc:  # pragma: no cover - provider/network dependent
        receipt.update(
            {
                "provider_ok": False,
                "outcome": "FAILED",
                "latency_ms": round((time.perf_counter() - started) * 1000, 2),
                "error_type": type(exc).__name__,
                "error": str(exc),
            }
        )
    destination = root / "evidence" / "live_integration_receipts" / "openchat_test.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"receipt": str(destination), "outcome": receipt["outcome"]}))


if __name__ == "__main__":
    main()
