"""
SQLite storage: conversations + context, long-term memories, contacts,
reminders, notes, to-dos, settings and logs. One small file: data/assistant.db
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from config.settings import DB_PATH, DEFAULT_SETTINGS, SETTING_CHOICES, SETTING_RANGES, TRUE_WORDS

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT DEFAULT 'New conversation',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL,                 -- user | assistant | tool
    content TEXT NOT NULL,
    source TEXT DEFAULT '',             -- voice | text | provider/model that answered
    created_at TEXT NOT NULL,
    untrusted INTEGER DEFAULT 0         -- 1 = may contain text written by strangers (web page, e-mail ...)
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    fact TEXT NOT NULL,
    category TEXT DEFAULT 'general',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    email TEXT DEFAULT '',
    phone TEXT DEFAULT '',
    notes TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    text TEXT NOT NULL,
    due_at TEXT NOT NULL,               -- ISO local time
    recurrence TEXT DEFAULT '',         -- '', daily, weekly, hourly, weekdays, every:<seconds>
    status TEXT DEFAULT 'pending',      -- pending | done | cancelled | failed
    created_at TEXT NOT NULL,
    last_fired_at TEXT DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    retry_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS notes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT DEFAULT '',
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task TEXT NOT NULL,
    done INTEGER DEFAULT 0,
    due TEXT DEFAULT '',
    priority TEXT DEFAULT 'normal',
    created_at TEXT NOT NULL,
    done_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS app_aliases (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    target TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS command_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tool TEXT NOT NULL,
    args TEXT DEFAULT '',
    result TEXT DEFAULT '',
    ok INTEGER DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS email_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recipients TEXT NOT NULL,
    subject TEXT DEFAULT '',
    body TEXT DEFAULT '',
    created_at TEXT NOT NULL
);
"""


ERROR_SOURCE = "error"        # messages.source of replies like "I couldn't reach the AI model"

# Too vague to pick out one item. "Forget it" means "never mind", not "delete every
# memory that contains the letters i and t".
_VAGUE = {"it", "that", "this", "them", "these", "those", "one", "the", "a", "an", "me", "you", "about", "about it",
          "about that", "done", "as done", "as", "is", "i", "my", "and", "to", "of", "in", "on", "something", "anything"}


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat(sep=" ")


def like(text: str) -> str:
    """'%text%' for LIKE ... ESCAPE '\\', with % and _ taken literally."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def forget_all_requested(what: str) -> bool:
    return what.strip().lower() in ("everything", "all", "all memories")


def matching(rows: list[dict], key: str, wanted: str) -> list[dict]:
    """
    Rows whose text contains the wanted words as whole words. If the phrase itself is not
    found, all of its words have to be there ("the electricity bill" finds "Pay electricity bill").
    """
    phrase = re.sub(r"\s+", " ", (wanted or "").strip().lower()).strip(" .,!?\"'")
    if not phrase or phrase in _VAGUE:
        return []

    def has(text: str, words: str, end: str = r"(?!\w)") -> bool:
        return re.search(rf"(?<!\w){re.escape(words)}{end}", text) is not None

    found = [r for r in rows if has(r[key].lower(), phrase)]
    if found:
        return found
    words = [w for w in re.findall(r"\w+", phrase) if w not in _VAGUE]
    # "electric bill" may also find "Pay electricity bill"
    return [r for r in rows if words and all(has(r[key].lower(), w, "" if len(w) >= 4 else r"(?!\w)") for w in words)]


class Memory:
    """Thread-safe wrapper around one SQLite connection."""

    def __init__(self, path: Path | str = DB_PATH):
        self.path = str(path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            self._conn.execute("PRAGMA busy_timeout = 5000")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
                self._conn.execute("PRAGMA synchronous = NORMAL")
            self._conn.executescript(SCHEMA)
            # Two copies may open the same old database at once.
            with self._conn:
                self._conn.execute("BEGIN IMMEDIATE")
                if "untrusted" not in {row["name"] for row in self._conn.execute("PRAGMA table_info(messages)")}:      # made by 2.2.0 or older
                    self._conn.execute("ALTER TABLE messages ADD COLUMN untrusted INTEGER DEFAULT 0")
                columns = {row["name"] for row in self._conn.execute("PRAGMA table_info(reminders)")}
                if "attempts" not in columns:
                    self._conn.execute("ALTER TABLE reminders ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0")
                if "retry_at" not in columns:
                    self._conn.execute("ALTER TABLE reminders ADD COLUMN retry_at TEXT NOT NULL DEFAULT ''")
        self._conversation_id: int | None = None

    # ------------------------------------------------------------------ core
    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            if self._conn.in_transaction:  # a reminder and its chat message commit together
                return self._conn.execute(sql, params)
            with self._conn:
                return self._conn.execute(sql, params)

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    def close(self):
        with self._lock:
            self._conn.close()

    # -------------------------------------------------------------- settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        rows = self.query("SELECT value FROM settings WHERE key = ?", (key,))
        base = DEFAULT_SETTINGS.get(key, default)
        if not rows:
            return base
        raw = rows[0]["value"]
        try:
            if isinstance(base, bool):
                return raw.strip().lower() in TRUE_WORDS
            if isinstance(base, (int, float)):
                number = float(raw)
                lo, hi = SETTING_RANGES.get(key, (number, number))
                number = min(hi, max(lo, number))
                return int(number) if isinstance(base, int) else number
        except (ValueError, OverflowError):
            return base
        if key in SETTING_CHOICES and raw not in SETTING_CHOICES[key]:
            return base
        return raw

    def set_setting(self, key: str, value: Any) -> None:
        if isinstance(value, bool):
            value = "true" if value else "false"
        self.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )

    def all_settings(self) -> dict:
        data = {k: self.get_setting(k) for k in DEFAULT_SETTINGS}
        for row in self.query("SELECT key, value FROM settings"):
            data.setdefault(row["key"], row["value"])
        return data

    # --------------------------------------------------------- conversations
    @property
    def conversation_id(self) -> int:
        if self._conversation_id is None:
            rows = self.query("SELECT id FROM conversations ORDER BY updated_at DESC, id DESC LIMIT 1")
            self._conversation_id = rows[0]["id"] if rows else self.new_conversation()
        return self._conversation_id

    def new_conversation(self, title: str = "New conversation") -> int:
        ts = now_iso()
        cur = self.execute("INSERT INTO conversations(title, created_at, updated_at) VALUES(?, ?, ?)", (title, ts, ts))
        self._conversation_id = cur.lastrowid
        return cur.lastrowid

    def switch_conversation(self, conversation_id: int) -> bool:
        if self.query("SELECT id FROM conversations WHERE id = ?", (conversation_id,)):
            self._conversation_id = conversation_id
            return True
        return False

    def add_message(self, role: str, content: str, source: str = "", untrusted: bool = False,
                    conversation_id: int | None = None) -> int | None:
        """
        Store a message in the current conversation, or in `conversation_id`.
        Returns None, and stores nothing, if that conversation was deleted.
        """
        cid = conversation_id or self.conversation_id
        ts = now_iso()
        try:
            cur = self.execute(
                "INSERT INTO messages(conversation_id, role, content, source, created_at, untrusted) VALUES(?, ?, ?, ?, ?, ?)",
                (cid, role, content, source, ts, int(untrusted)),
            )
        except sqlite3.IntegrityError:                  # the conversation is gone (foreign key)
            if conversation_id is None:
                raise
            return None
        self.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (ts, cid))
        if role == "user":
            conv = self.query("SELECT title FROM conversations WHERE id = ?", (cid,))
            if conv and conv[0]["title"] == "New conversation":
                title = content.strip().replace("\n", " ")
                self.execute("UPDATE conversations SET title = ? WHERE id = ?", (title[:60], cid))
        return cur.lastrowid

    def recent_messages(self, limit: int = 12, conversation_id: int | None = None) -> list[dict]:
        cid = conversation_id or self.conversation_id
        rows = self.query(
            "SELECT id, role, content, source, created_at, untrusted FROM messages WHERE conversation_id = ? "
            "AND role IN ('user', 'assistant') ORDER BY id DESC LIMIT ?",
            (cid, limit),
        )
        return list(reversed(rows))

    def context(self, limit: int = 12, conversation_id: int | None = None) -> tuple[list[dict], bool]:
        """
        What the AI gets to see: like recent_messages, without failed turns ("no internet" ...).
        Also returns whether any of it may contain text written by strangers.
        """
        messages: list[dict] = []
        for m in self.recent_messages(limit * 2, conversation_id):
            failed = m["role"] == "assistant" and (
                m["source"] == ERROR_SOURCE or m["content"].startswith("I couldn't reach the AI model"))
            if failed:                                  # drop the question as well, or the AI answers it later
                if messages and messages[-1]["role"] == "user":
                    messages.pop()
            elif m["content"]:
                messages.append(m)
        messages = messages[-limit:] if limit else []
        return [{"role": m["role"], "content": m["content"]} for m in messages], any(m["untrusted"] for m in messages)

    def context_messages(self, limit: int = 12) -> list[dict]:
        return self.context(limit)[0]

    def list_conversations(self, limit: int = 50) -> list[dict]:
        return self.query(
            "SELECT c.id, c.title, c.created_at, c.updated_at, COUNT(m.id) AS messages FROM conversations c "
            "LEFT JOIN messages m ON m.conversation_id = c.id GROUP BY c.id ORDER BY c.updated_at DESC, c.id DESC LIMIT ?",
            (limit,),
        )

    def search_history(self, text: str, limit: int = 10) -> list[dict]:
        return self.query(
            "SELECT m.role, m.content, m.created_at, m.untrusted, c.title FROM messages m JOIN conversations c "
            "ON c.id = m.conversation_id WHERE m.content LIKE ? ESCAPE '\\' ORDER BY m.id DESC LIMIT ?",
            (like(text), limit),
        )

    def delete_conversation(self, conversation_id: int) -> None:
        self.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        if self._conversation_id == conversation_id:
            self._conversation_id = None

    # -------------------------------------------------------------- memories
    def remember(self, fact: str, category: str = "general") -> int:
        fact = fact.strip()
        for row in self.list_memories():
            if row["fact"].lower() == fact.lower():
                return row["id"]
        return self.execute(
            "INSERT INTO memories(fact, category, created_at) VALUES(?, ?, ?)", (fact, category, now_iso())
        ).lastrowid

    def list_memories(self) -> list[dict]:
        return self.query("SELECT id, fact, category, created_at FROM memories ORDER BY id")

    def forget(self, text_or_id: str | int) -> int:
        if forget_all_requested(str(text_or_id)):
            return self.execute("DELETE FROM memories").rowcount
        if isinstance(text_or_id, str) and not text_or_id.isdigit():
            found = self.find_memories(text_or_id)
            if len(found) != 1:
                return 0
            text_or_id = found[0]["id"]
        return self.execute("DELETE FROM memories WHERE id = ?", (int(text_or_id),)).rowcount

    def find_memories(self, text: str) -> list[dict]:
        number = text.strip().removeprefix("#")
        if number.isdigit():
            return self.query("SELECT * FROM memories WHERE id = ?", (int(number),))
        return matching(self.list_memories(), "fact", re.sub(r"^(?:about|that|the fact that)\s+", "", text, flags=re.I))

    # -------------------------------------------------------------- contacts
    def upsert_contact(self, name: str, email: str = "", phone: str = "", notes: str = "") -> None:
        existing = self.query("SELECT * FROM contacts WHERE name = ?", (name.strip(),))
        if existing:
            c = existing[0]
            self.execute(
                "UPDATE contacts SET email = ?, phone = ?, notes = ? WHERE id = ?",
                (email or c["email"], phone or c["phone"], notes or c["notes"], c["id"]),
            )
        else:
            self.execute(
                "INSERT INTO contacts(name, email, phone, notes, created_at) VALUES(?, ?, ?, ?, ?)",
                (name.strip(), email.strip(), phone.strip(), notes, now_iso()),
            )

    def list_contacts(self) -> list[dict]:
        return self.query("SELECT id, name, email, phone, notes FROM contacts ORDER BY name")

    def delete_contact(self, name: str | int) -> int:
        if isinstance(name, int):
            return self.execute("DELETE FROM contacts WHERE id = ?", (name,)).rowcount
        c = self.find_contact(name)
        return self.execute("DELETE FROM contacts WHERE id = ?", (c["id"],)).rowcount if c else 0

    def match_contacts(self, name: str) -> list[dict]:
        """
        Everyone the name could mean, best kind of match only: the exact name, else a part of it
        ("ritesh" → "Ritesh Kumar"), else a spelling that is almost the same ("Ritesh" / "Hritesh").
        More than one result means: ask which one. Guessing could send a mail to the wrong person.
        """
        name = re.sub(r"\s+", " ", (name or "")).strip().lower()
        if not name:
            return []
        contacts = self.list_contacts()
        exact = [c for c in contacts if c["name"].lower() == name]
        if exact:
            return exact
        words = name.split()
        part = [c for c in contacts if all(any(w == p for p in c["name"].lower().split()) for w in words)]
        if part:
            return part
        starts = [c for c in contacts if len(name) >= 3 and c["name"].lower().startswith(name)]
        if starts:
            return starts
        close = []
        for c in contacts:
            cname = c["name"].lower()
            score = max(SequenceMatcher(None, name, cname).ratio(), SequenceMatcher(None, name, cname.split()[0]).ratio())
            if score >= 0.82:
                close.append((score, c))
        return [c for _, c in sorted(close, key=lambda x: -x[0])]

    def find_contact(self, name: str) -> dict | None:
        """The contact, if the name is clear enough to mean exactly one."""
        found = self.match_contacts(name)
        return found[0] if len(found) == 1 else None

    # ------------------------------------------------------------- reminders
    def add_reminder(self, text: str, due_at: datetime, recurrence: str = "") -> int:
        return self.execute(
            "INSERT INTO reminders(text, due_at, recurrence, created_at) VALUES(?, ?, ?, ?)",
            (text, due_at.replace(microsecond=0).isoformat(sep=" "), recurrence, now_iso()),
        ).lastrowid

    def list_reminders(self, include_done: bool = False, *, include_failed: bool = False) -> list[dict]:
        sql = "SELECT * FROM reminders"
        if not include_done:
            sql += " WHERE status IN ('pending', 'failed')" if include_failed else " WHERE status = 'pending'"
        return self.query(sql + " ORDER BY due_at")

    def due_reminders(self, now: datetime) -> list[dict]:
        stamp = now.isoformat(sep=" ")
        return self.query(
            "SELECT * FROM reminders WHERE status = 'pending' AND due_at <= ? AND retry_at <= ? ORDER BY due_at",
            (stamp, stamp),
        )

    def update_reminder(self, rid: int, **fields) -> None:
        if not fields:
            return
        if "due_at" in fields or fields.get("status") == "done":
            fields.update(attempts=0, retry_at="")
        cols = ", ".join(f"{k} = ?" for k in fields)
        self.execute(f"UPDATE reminders SET {cols} WHERE id = ?", (*fields.values(), rid))

    @contextmanager
    def claim_reminder(self, row: dict, *, retry_at: str, next_due: str):
        """Only do database work here. A crash rolls back both the claim and the chat message."""
        failure = None
        with self._lock:
            previous = self._conversation_id
            try:
                with self._conn:
                    claimed = self._conn.execute(
                        "UPDATE reminders SET attempts = attempts + 1 WHERE id = ? AND due_at = ? "
                        "AND status = 'pending' AND attempts = ? AND retry_at = ?",
                        (row["id"], row["due_at"], row["attempts"], row["retry_at"]),
                    )
                    if not claimed.rowcount:
                        yield False
                        return
                    # Keep the attempt count if saving the message fails. Another scheduler
                    # cannot take over between undoing the message and recording the retry.
                    self._conn.execute("SAVEPOINT delivery")
                    try:
                        yield True
                    except Exception as exc:
                        self._conn.execute("ROLLBACK TO delivery")
                        self._failed_attempt(row["id"], retry_at, next_due)
                        failure = exc
                if failure is not None:
                    raise failure
            except BaseException:
                self._conversation_id = previous  # creating the first conversation may have rolled back
                raise

    def _failed_attempt(self, rid: int, retry_at: str, next_due: str) -> None:
        if retry_at:
            self.update_reminder(rid, retry_at=retry_at)
        elif next_due:
            # Keep the original id for the series. Only this occurrence failed.
            self.execute("INSERT INTO reminders(text, due_at, status, created_at, attempts) "
                         "SELECT text, due_at, 'failed', created_at, attempts FROM reminders WHERE id = ?", (rid,))
            self.update_reminder(rid, due_at=next_due)
        else:
            self.update_reminder(rid, status="failed", retry_at="")

    def cancel_reminder(self, rid_or_text: str | int) -> int:
        if isinstance(rid_or_text, int) or str(rid_or_text).isdigit():
            return self.execute(
                "UPDATE reminders SET status = 'cancelled' WHERE id = ? AND status IN ('pending', 'failed')", (int(rid_or_text),)
            ).rowcount
        if str(rid_or_text).strip().lower() in ("all", "everything", "all reminders"):
            return self.execute("UPDATE reminders SET status = 'cancelled' WHERE status IN ('pending', 'failed')").rowcount
        found = matching(self.list_reminders(), "text", str(rid_or_text))
        for row in found:
            self.update_reminder(row["id"], status="cancelled")
        return len(found)

    # ----------------------------------------------------------------- notes
    def add_note(self, content: str, title: str = "") -> int:
        title = title or content.strip().split("\n")[0][:50]
        return self.execute(
            "INSERT INTO notes(title, content, created_at) VALUES(?, ?, ?)", (title, content, now_iso())
        ).lastrowid

    def list_notes(self, search: str = "") -> list[dict]:
        if search:
            return self.query(
                "SELECT * FROM notes WHERE content LIKE ? ESCAPE '\\' OR title LIKE ? ESCAPE '\\' ORDER BY id DESC",
                (like(search), like(search)),
            )
        return self.query("SELECT * FROM notes ORDER BY id DESC")

    def delete_note(self, note_id: int) -> int:
        return self.execute("DELETE FROM notes WHERE id = ?", (note_id,)).rowcount

    # ----------------------------------------------------------------- todos
    def add_todo(self, task: str, due: str = "", priority: str = "normal") -> int:
        return self.execute(
            "INSERT INTO todos(task, due, priority, created_at) VALUES(?, ?, ?, ?)", (task, due, priority, now_iso())
        ).lastrowid

    def list_todos(self, include_done: bool = False) -> list[dict]:
        sql = "SELECT * FROM todos" + ("" if include_done else " WHERE done = 0")
        return self.query(sql + " ORDER BY done, CASE priority WHEN 'high' THEN 0 WHEN 'normal' THEN 1 ELSE 2 END, id")

    def match_todos(self, id_or_text: str | int) -> list[dict]:
        number = str(id_or_text).strip().removeprefix("#")
        if number.isdigit():
            return self.query("SELECT * FROM todos WHERE id = ?", (int(number),))
        return matching(self.list_todos(), "task", str(id_or_text))

    def _match_todo(self, id_or_text: str | int) -> dict | None:
        rows = self.match_todos(id_or_text)
        return rows[0] if len(rows) == 1 else None

    def set_todo_done(self, todo_id: int, done: bool) -> None:
        self.execute("UPDATE todos SET done = ?, done_at = ? WHERE id = ?", (int(done), now_iso() if done else "", todo_id))

    def complete_todo(self, id_or_text: str | int) -> dict | None:
        t = self._match_todo(id_or_text)
        if t:
            self.execute("UPDATE todos SET done = 1, done_at = ? WHERE id = ?", (now_iso(), t["id"]))
        return t

    def delete_todo(self, id_or_text: str | int) -> dict | None:
        t = self._match_todo(id_or_text)
        if t:
            self.execute("DELETE FROM todos WHERE id = ?", (t["id"],))
        return t

    # ------------------------------------------------------------ app aliases
    def set_app_alias(self, name: str, target: str) -> None:
        self.execute(
            "INSERT INTO app_aliases(name, target) VALUES(?, ?) ON CONFLICT(name) DO UPDATE SET target = excluded.target",
            (name.strip(), target.strip()),
        )

    def app_aliases(self) -> dict[str, str]:
        return {r["name"].lower(): r["target"] for r in self.query("SELECT name, target FROM app_aliases")}

    # ------------------------------------------------------------------ logs
    def log_command(self, tool: str, args: dict, result: str, ok: bool = True) -> None:
        self.execute(
            "INSERT INTO command_log(tool, args, result, ok, created_at) VALUES(?, ?, ?, ?, ?)",
            (tool, json.dumps(args, ensure_ascii=False)[:2000], (result or "")[:2000], int(ok), now_iso()),
        )

    def log_email(self, recipients: str, subject: str, body: str) -> None:
        self.execute(
            "INSERT INTO email_log(recipients, subject, body, created_at) VALUES(?, ?, ?, ?)",
            (recipients, subject, body, now_iso()),
        )

    def usage_stats(self) -> dict:
        return {
            "conversations": self.query("SELECT COUNT(*) n FROM conversations")[0]["n"],
            "messages": self.query("SELECT COUNT(*) n FROM messages")[0]["n"],
            "commands": self.query("SELECT COUNT(*) n FROM command_log")[0]["n"],
            "top_commands": self.query(
                "SELECT tool, COUNT(*) n FROM command_log GROUP BY tool ORDER BY n DESC LIMIT 5"
            ),
        }
