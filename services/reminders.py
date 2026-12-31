"""Background scheduler for reminders, alarms and timers (persisted in SQLite,
so they survive restarts; reminders missed while the app was closed fire on start)."""

from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Callable

from core.timeparse import next_occurrence
from utils.logger import get_logger

log = get_logger("reminders")
RETRY_DELAYS = (5, 15)  # seconds after each failure, then stop


def desktop_notify(title: str, message: str) -> None:
    """A Windows notification, for when there is no tray icon to show it (terminal mode)."""
    try:
        from plyer import notification

        notification.notify(title=title, message=message[:250], app_name="Voice Assistant", timeout=10)
    except Exception as e:  # noqa: BLE001
        log.debug("Notification failed: %s", e)


class ReminderScheduler:
    def __init__(self, memory, on_fire: Callable[[dict, bool], Callable[[], None] | None],
                 *, on_failed: Callable[[], None] | None = None):
        self.memory = memory
        self.on_fire = on_fire          # store the message and return any work to do after commit
        self.on_failed = on_failed
        self._stop = threading.Event()
        self.last_fired: dict | None = None
        self._thread = threading.Thread(target=self._loop, name="reminders", daemon=True)

    def start(self) -> None:
        if not self._thread.is_alive() and not self._stop.is_set():
            self._thread.start()

    @property
    def running(self) -> bool:
        return self._thread.is_alive()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.check()
            except Exception as e:  # noqa: BLE001
                log.error("Reminder check failed: %s", e)
            self._stop.wait(1.0)

    def check(self, now: datetime | None = None) -> list[dict]:
        now = now or datetime.now()
        fired = []
        for r in self.memory.due_reminders(now):
            due = datetime.fromisoformat(r["due_at"])
            missed = (now - due).total_seconds() > 90
            nxt = next_occurrence(due, r["recurrence"], now)
            next_due = nxt.isoformat(sep=" ") if nxt else ""
            attempt = r["attempts"]
            retry_at = ""
            if attempt < len(RETRY_DELAYS):
                retry_at = (now + timedelta(seconds=RETRY_DELAYS[attempt])).isoformat(sep=" ")
            try:
                with self.memory.claim_reminder(r, retry_at=retry_at, next_due=next_due) as claimed:
                    if not claimed:
                        continue
                    notify = self.on_fire(r, missed)
                    change = {"due_at": next_due} if next_due else {"status": "done"}
                    self.memory.update_reminder(r["id"], last_fired_at=now.isoformat(sep=" "), **change)
            except Exception as e:  # noqa: BLE001
                log.error("Reminder delivery failed: %s", e)
                if not retry_at and self.on_failed:
                    self.on_failed()
                continue
            self.last_fired = r
            fired.append(r)
            if notify is not None:
                try:
                    notify()
                except Exception as e:  # noqa: BLE001
                    log.error("Reminder saved but notification failed: %s", e)
        return fired
