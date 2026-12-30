"""Reminder delivery uses a fixed clock and only the test database."""

import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from helpers import make_assistant
from core.memory import Memory
from services.reminders import ReminderScheduler


class DeliveryTests(unittest.TestCase):
    now = datetime(2026, 1, 5, 9)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"

    def connect(self):
        db = Memory(self.path)
        self.addCleanup(db.close)
        return db

    def test_retry_after_restart_and_stale_second_scheduler(self):
        first, second = self.connect(), self.connect()
        first.add_reminder("test", self.now)
        stale = second.due_reminders(self.now)
        fire = Mock(side_effect=[RuntimeError("busy"), None])
        scheduler = ReminderScheduler(first, fire)
        with self.assertLogs("assistant.reminders", "ERROR"):
            self.assertEqual(scheduler.check(self.now), [])
        self.assertIsNone(scheduler.last_fired)
        row, = first.list_reminders()
        self.assertEqual(row["last_fired_at"], "")
        first.close()
        other = ReminderScheduler(second, fire)
        with patch.object(second, "due_reminders", return_value=stale):
            self.assertEqual(other.check(self.now), [])
        restarted = ReminderScheduler(self.connect(), fire)
        self.assertEqual(restarted.check(self.now + timedelta(seconds=4)), [])
        retry = self.now + timedelta(seconds=5)
        with patch.object(second, "due_reminders", return_value=second.due_reminders(retry)):
            self.assertEqual(len(restarted.check(retry)), 1)
            self.assertEqual(other.check(retry), [])
        self.assertEqual(fire.call_count, 2)
        self.assertEqual(second.list_reminders(include_done=True)[0]["status"], "done")

    def test_daily_stays_due_until_success_and_next_occurrence_has_a_fresh_budget(self):
        db = self.connect()
        db.add_reminder("test", self.now, "daily")
        scheduler = ReminderScheduler(db, Mock(side_effect=[OSError(), None]))
        with self.assertLogs("assistant.reminders", "ERROR"):
            scheduler.check(self.now)
        self.assertEqual(db.list_reminders()[0]["due_at"], "2026-01-05 09:00:00")
        scheduler.check(self.now + timedelta(seconds=5))
        row, = db.list_reminders()
        self.assertEqual((row["due_at"], row["attempts"], row["retry_at"]), ("2026-01-06 09:00:00", 0, ""))

    def test_final_failure_is_visible_and_stops_retrying(self):
        a, _, events = make_assistant(mode="rules")
        a.memory.add_reminder("pick up parcel", self.now)
        with (patch.object(a.memory, "add_message", side_effect=RuntimeError("busy")) as save,
              self.assertLogs("assistant.reminders", "ERROR")):
            for seconds, attempts in [(0, 1), (4, 1), (5, 2), (19, 2), (20, 3), (200, 3)]:
                self.assertEqual(a.scheduler.check(self.now + timedelta(seconds=seconds)), [])
                self.assertEqual(save.call_count, attempts)
        self.assertIn(("data_changed", {"table": "reminders"}), events)
        self.assertEqual(a.memory.list_reminders(), [])
        self.assertIn("failed", a.handle("show my reminders").lower())
        self.assertEqual(a.memory.list_reminders(include_done=True)[0]["status"], "failed")

    def test_failed_occurrence_does_not_stop_the_daily_schedule(self):
        db = self.connect()
        rid = db.add_reminder("test", self.now, "daily")
        fire = Mock(side_effect=[OSError(), OSError(), OSError(), None])
        scheduler = ReminderScheduler(db, fire)
        with self.assertLogs("assistant.reminders", "ERROR"):
            for seconds in (0, 5, 20):
                scheduler.check(self.now + timedelta(seconds=seconds))
        failed, tomorrow = db.list_reminders(include_failed=True)
        self.assertEqual((failed["status"], failed["due_at"]), ("failed", "2026-01-05 09:00:00"))
        self.assertEqual((tomorrow["id"], tomorrow["due_at"]), (rid, "2026-01-06 09:00:00"))
        db.cancel_reminder(failed["id"])
        self.assertEqual(len(scheduler.check(self.now + timedelta(days=1))), 1)

    def test_move_or_cancel_during_backoff(self):
        db = self.connect()
        moved = db.add_reminder("first", self.now)
        cancelled = db.add_reminder("second", self.now)
        scheduler = ReminderScheduler(db, Mock(side_effect=[OSError(), OSError(), None]))
        with self.assertLogs("assistant.reminders", "ERROR"):
            scheduler.check(self.now)
        db.cancel_reminder(cancelled)
        db.update_reminder(moved, due_at="2026-01-05 09:00:02")
        fired, = scheduler.check(self.now + timedelta(seconds=2))
        self.assertEqual((fired["id"], fired["attempts"]), (moved, 0))
        self.assertEqual(scheduler.check(self.now + timedelta(minutes=1)), [])

    def test_chat_rollback_and_speech_failure_do_not_duplicate_the_message(self):
        a, _, events = make_assistant(mode="rules")
        a.memory.add_reminder("test", self.now)
        save = a.memory.add_message

        def interrupted(*args):
            save(*args)
            raise RuntimeError("interrupted during delivery")

        with patch.object(a.memory, "add_message", interrupted), self.assertLogs("assistant.reminders", "ERROR"):
            self.assertEqual(a.scheduler.check(self.now), [])
        self.assertEqual(a.memory.query("SELECT * FROM messages"), [])
        with patch.object(a, "say", side_effect=OSError()), self.assertLogs("assistant.reminders", "ERROR"):
            self.assertEqual(len(a.scheduler.check(self.now + timedelta(seconds=5))), 1)
        self.assertEqual(a.scheduler.check(self.now + timedelta(minutes=5)), [])
        message, = a.memory.recent_messages()
        self.assertEqual([d["id"] for kind, d in events if kind == "reminder"], [message["id"]])

    def test_interrupted_delivery_on_an_old_database_remains_due(self):
        conn = sqlite3.connect(self.path)
        conn.execute("CREATE TABLE reminders (id INTEGER PRIMARY KEY, text TEXT, due_at TEXT, recurrence TEXT, "
                     "status TEXT DEFAULT 'pending', created_at TEXT, last_fired_at TEXT DEFAULT '')")
        conn.execute("INSERT INTO reminders(text, due_at, recurrence) VALUES('test', '2026-01-05 09:00:00', '')")
        conn.commit()
        conn.close()
        db = self.connect()
        scheduler = ReminderScheduler(db, Mock(side_effect=KeyboardInterrupt))
        with self.assertRaises(KeyboardInterrupt):
            scheduler.check(self.now)
        db.close()
        self.assertEqual(len(ReminderScheduler(self.connect(), lambda *_: None).check(self.now)), 1)
