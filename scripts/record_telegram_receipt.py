"""Send a Telegram test and write a redacted live-integration receipt."""

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codebase"))

import httpx

from setuforge_app.config import Settings


def main() -> None:
    """Record provider response metadata without writing secrets to evidence."""

    root = Path(__file__).resolve().parents[1]
    settings = Settings()
    started = datetime.now(timezone.utc)
    receipt = {
        "provider": "Telegram Bot API",
        "operation": "sendMessage",
        "observed_at_utc": started.isoformat(),
        "destination_alias": "configured_telegram_chat",
        "token_redacted": True,
    }
    try:
        response = httpx.post(
            f"https://api.telegram.org/bot{settings.telegram_bot_token}/sendMessage",
            json={"chat_id": settings.telegram_chat_id, "text": "SetuForge live integration receipt test."},
            timeout=15,
        )
        payload = response.json()
        receipt.update({
            "http_status": response.status_code,
            "provider_ok": payload.get("ok", False),
            "provider_message_id": payload.get("result", {}).get("message_id"),
            "outcome": "ACCEPTED" if payload.get("ok") else "REJECTED",
            "error": payload.get("description"),
        })
    except Exception as exc:
        receipt.update({"provider_ok": False, "outcome": "FAILED", "error": str(exc)})
    destination = root / "evidence" / "live_integration_receipts" / "telegram_test.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"receipt": str(destination), "outcome": receipt["outcome"]}))


if __name__ == "__main__":
    main()
