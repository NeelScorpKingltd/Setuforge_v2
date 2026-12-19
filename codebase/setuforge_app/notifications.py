"""Safe notification outbox helpers and bounded retry worker."""

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

import httpx


@dataclass(frozen=True)
class NotificationRequest:
    """A recipient/message pair accepted by the notification boundary."""

    plan_id: str
    recipient: str
    message: str
    idempotency_key: str


class NotificationSender(Protocol):
    """Provider boundary; implementations must be idempotent by key."""

    def send(self, recipient: str, message: str, idempotency_key: str) -> str: ...


class NotificationWorker:
    """Process pending outbox rows without coupling the app to an email vendor."""

    def __init__(self, repository: Any, sender: NotificationSender, max_attempts: int = 3) -> None:
        self.repository = repository
        self.sender = sender
        self.max_attempts = max_attempts

    def run_once(self, limit: int = 50) -> dict[str, int]:
        """Send one bounded batch and leave failed rows available for retry."""

        sent = failed = retried = 0
        for row in self.repository.pending_notifications(limit):
            try:
                provider_id = self.sender.send(row["recipient"], row["message"], row["idempotency_key"])
                self.repository.mark_notification_sent(row["notification_id"], provider_id)
                sent += 1
            except Exception as exc:  # provider failures are durable state, not crashes
                attempts = int(row.get("attempts", 0)) + 1
                if attempts >= self.max_attempts:
                    self.repository.mark_notification_failed(row["notification_id"], str(exc), attempts)
                    failed += 1
                else:
                    self.repository.mark_notification_retry(row["notification_id"], str(exc), attempts, 2 ** (attempts - 1))
                    retried += 1
        return {"sent": sent, "retried": retried, "failed": failed}


class WebhookNotificationSender:
    """Minimal provider adapter with idempotency propagation."""

    def __init__(self, url: str) -> None:
        self.url = url

    def send(self, recipient: str, message: str, idempotency_key: str) -> str:
        """POST one allowlisted message and return the provider request ID."""

        if not self.url:
            raise RuntimeError("notification webhook is not configured")
        response = httpx.post(
            self.url, json={"recipient": recipient, "message": message},
            headers={"Idempotency-Key": idempotency_key}, timeout=10,
        )
        response.raise_for_status()
        return response.headers.get("X-Request-ID", idempotency_key)


class TelegramNotificationSender:
    """Send one message through Telegram's Bot API."""

    def __init__(self, bot_token: str, default_chat_id: str = "") -> None:
        self.bot_token = bot_token
        self.default_chat_id = default_chat_id

    def send(self, recipient: str, message: str, idempotency_key: str) -> str:
        """Send to the row recipient, or the configured default chat ID."""

        chat_id = recipient or self.default_chat_id
        if not self.bot_token or not chat_id:
            raise RuntimeError("Telegram bot token and chat ID are not configured")
        response = httpx.post(
            f"https://api.telegram.org/bot{self.bot_token}/sendMessage",
            json={"chat_id": chat_id, "text": message}, timeout=10,
        )
        response.raise_for_status()
        payload = response.json()
        if not payload.get("ok"):
            raise RuntimeError(payload.get("description", "Telegram rejected the message"))
        return str(payload.get("result", {}).get("message_id", idempotency_key))


def build_outbox_requests(plan_id: str, message: str, configured_recipients: str) -> list[NotificationRequest]:
    """Create deduplicated requests only for explicitly configured recipients."""

    recipients = sorted({item.strip() for item in configured_recipients.split(",") if item.strip()})
    return [
        NotificationRequest(plan_id, recipient, message, f"{plan_id}:{recipient}")
        for recipient in recipients
    ]
