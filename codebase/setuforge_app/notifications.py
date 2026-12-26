"""Safe notification outbox helpers and bounded retry worker."""

import hashlib
import hmac
import json
import logging
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlparse

import httpx

logger = logging.getLogger(__name__)


def is_placeholder_recipient(recipient: str) -> bool:
    """Block non-deliverable ``.test`` placeholder email domains or webhook hosts."""

    value = str(recipient or "").strip().lower()
    if not value:
        return False
    if "@" in value:
        domain = value.rsplit("@", 1)[1].strip("<>[] ")
        return domain == "test" or domain.endswith(".test")
    if "://" in value:
        host = (urlparse(value).hostname or "").lower()
        return host == "test" or host.endswith(".test")
    return value == "test" or value.endswith(".test")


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

        accepted = failed = retried = 0
        for row in self.repository.pending_notifications(limit):
            attempts = int(row.get("attempts", 0)) + 1
            if is_placeholder_recipient(str(row.get("recipient") or "")):
                self.repository.mark_notification_failed(
                    row["notification_id"],
                    "Blocked non-deliverable .test placeholder recipient",
                    attempts,
                )
                failed += 1
                continue
            try:
                provider_id = self.sender.send(row["recipient"], row["message"], row["idempotency_key"])
                self.repository.mark_notification_sent(row["notification_id"], provider_id)
                accepted += 1
            except Exception as exc:  # provider failures are durable state, not crashes
                if attempts >= self.max_attempts:
                    self.repository.mark_notification_failed(row["notification_id"], str(exc), attempts)
                    failed += 1
                else:
                    self.repository.mark_notification_retry(row["notification_id"], str(exc), attempts, 2 ** (attempts - 1))
                    retried += 1
        return {"accepted": accepted, "sent": accepted, "retried": retried, "failed": failed}


class WebhookNotificationSender:
    """Minimal authenticated provider adapter with idempotency propagation."""

    def __init__(self, url: str, secret: str = "") -> None:
        self.url = url
        self.secret = secret

    def send(self, recipient: str, message: str, idempotency_key: str) -> str:
        """POST one allowlisted message and return the provider request ID."""

        if not self.url:
            raise RuntimeError("notification webhook is not configured")
        body = json.dumps(
            {"recipient": recipient, "message": message},
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Idempotency-Key": idempotency_key,
        }
        if self.secret:
            sig = hmac.new(self.secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
            headers["Authorization"] = f"Bearer {self.secret}"
            headers["X-SetuForge-Signature"] = f"sha256={sig}"
        response = httpx.post(self.url, content=body, headers=headers, timeout=10)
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
    """Create deduplicated requests only for explicitly configured non-placeholder recipients."""

    recipients = sorted({item.strip() for item in configured_recipients.split(",") if item.strip()})
    valid: list[NotificationRequest] = []
    for recipient in recipients:
        if is_placeholder_recipient(recipient):
            logger.warning("notification_recipient_blocked reason=placeholder_test recipient=%s", recipient)
            continue
        valid.append(NotificationRequest(plan_id, recipient, message, f"{plan_id}:{recipient}"))
    return valid
