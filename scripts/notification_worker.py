"""Run the durable Supabase notification outbox worker."""

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "codebase"))

from setuforge_app.config import Settings
from setuforge_app.notifications import NotificationWorker, TelegramNotificationSender, WebhookNotificationSender
from setuforge_app.repositories import SupabaseRepository


def main() -> None:
    """Process one batch, or poll every configured interval."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--once", action="store_true", help="process one batch and exit")
    parser.add_argument("--interval", type=int, default=15)
    args = parser.parse_args()
    settings = Settings()
    repository = SupabaseRepository(settings)
    sender = (
        TelegramNotificationSender(settings.telegram_bot_token, settings.telegram_chat_id)
        if settings.notification_provider.lower() == "telegram"
        else WebhookNotificationSender(settings.notification_webhook_url, settings.notification_webhook_secret)
    )
    worker = NotificationWorker(repository, sender, max_attempts=settings.max_notification_attempts)
    while True:
        print(worker.run_once())
        if args.once:
            return
        time.sleep(max(1, args.interval))


if __name__ == "__main__":
    main()
