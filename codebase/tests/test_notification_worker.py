from setuforge_app.notifications import NotificationWorker


class FakeRepository:
    def __init__(self):
        self.rows = [{"notification_id": 1, "recipient": "ops@example.com", "message": "approved", "idempotency_key": "k1", "attempts": 0}]
        self.events = []

    def pending_notifications(self, limit): return self.rows
    def mark_notification_sent(self, notification_id, provider_id): self.events.append(("SENT", notification_id, provider_id))
    def mark_notification_retry(self, notification_id, error, attempts, delay_seconds): self.events.append(("RETRY", attempts, delay_seconds))
    def mark_notification_failed(self, notification_id, error, attempts): self.events.append(("FAILED", attempts))


class FailingSender:
    def send(self, recipient, message, idempotency_key): raise RuntimeError("temporary")


def test_worker_retries_then_marks_terminal_failure():
    repository = FakeRepository()
    worker = NotificationWorker(repository, FailingSender(), max_attempts=2)
    assert worker.run_once() == {"sent": 0, "retried": 1, "failed": 0}
    repository.rows[0]["attempts"] = 1
    assert worker.run_once() == {"sent": 0, "retried": 0, "failed": 1}
    assert repository.events == [("RETRY", 1, 1), ("FAILED", 2)]
