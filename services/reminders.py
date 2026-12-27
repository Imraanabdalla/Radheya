"""Background scheduler for reminders, alarms and timers (persisted in SQLite,
so they survive restarts; reminders missed while the app was closed fire on start)."""

from __future__ import annotations

import threading
from datetime import datetime
from typing import Callable

from core.timeparse import next_occurrence
from utils.logger import get_logger

log = get_logger("reminders")


def desktop_notify(title: str, message: str) -> None:
    """A Windows notification, for when there is no tray icon to show it (terminal mode)."""
    try:
        from plyer import notification

        notification.notify(title=title, message=message[:250], app_name="Voice Assistant", timeout=10)
    except Exception as e:  # noqa: BLE001
        log.debug("Notification failed: %s", e)


class ReminderScheduler:
    def __init__(self, memory, on_fire: Callable[[dict, bool], None]):
        self.memory = memory
        self.on_fire = on_fire          # (reminder row, missed?)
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
            change = {"due_at": nxt.isoformat(sep=" ")} if nxt else {"status": "done"}
            if not self.memory.claim_reminder(r, last_fired_at=now.isoformat(sep=" "), **change):
                continue                    # the window and the web version may share one database
            self.last_fired = r
            fired.append(r)
            try:
                self.on_fire(r, missed)
            except Exception as e:  # noqa: BLE001
                log.error("on_fire failed: %s", e)
        return fired
