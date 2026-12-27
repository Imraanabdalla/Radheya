"""
E-mail: send (SMTP, with CC and attachments) and read the inbox (IMAP).
Recipients can be contact names ("Ritesh"), several names, or addresses.
Credentials come only from .env (EMAIL_ADDRESS / EMAIL_APP_PASSWORD).
For Gmail create an *App password*: Google Account → Security → App passwords.
"""

from __future__ import annotations

import email
import imaplib
import mimetypes
import re
import smtplib
import ssl
from dataclasses import dataclass, field
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parseaddr
from pathlib import Path

from config import settings as cfg
from services.web import html_to_text
from utils.logger import get_logger

log = get_logger("email")
EMAIL_RE = re.compile(r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
NOT_SET_UP = ("E-mail isn't set up. Add EMAIL_ADDRESS and EMAIL_APP_PASSWORD to the .env file "
              "(for Gmail use an App password).")
MAX_FETCH = 200_000             # bytes per message: enough for the text, without the attachments
MAX_ATTACHMENTS = 20_000_000    # most mail servers refuse more


@dataclass
class Recipients:
    addresses: list[str] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)       # "Ritesh Patil <ritesh@example.com>"
    problem: str = ""                                     # why it can't be sent yet


def _spoken_address(text: str) -> str:
    """'ritesh at example dot com' → 'ritesh@example.com'"""
    if "@" not in text and re.search(r"\bat\b.+\bdot\b", text, re.I):
        text = re.sub(r"\s+dot\s+", ".", re.sub(r"\s+at\s+", "@", text, count=1, flags=re.I), flags=re.I)
        text = text.replace(" ", "").lower()
    return text


class EmailService:
    def __init__(self, memory):
        self.memory = memory
        self._inbox_cache: list[dict] = []

    @staticmethod
    def configured() -> bool:
        return bool(cfg.EMAIL_ADDRESS and cfg.EMAIL_APP_PASSWORD)

    # ------------------------------------------------------------------ send
    def resolve(self, to: str | list) -> Recipients:
        """Names and addresses → addresses. Never guesses between two people."""
        items = to if isinstance(to, list) else re.split(r"\s*[,;]\s*|\s+and\s+", str(to or ""))
        result = Recipients()
        for item in (str(i).strip() for i in items):
            if not item:
                continue
            name, address = parseaddr(item) if "<" in item else ("", _spoken_address(item))
            if EMAIL_RE.match(address):
                label = f"{name} <{address}>" if name else address
            else:
                found = self.memory.match_contacts(item)
                if len(found) > 1:
                    result.problem = f"Which {item} do you mean: {', '.join(c['name'] for c in found[:5])}?"
                    return result
                if not found or not found[0].get("email"):
                    who = found[0]["name"] if found else item
                    result.problem = (f"I don't have an e-mail address for {who}. "
                                      f"Say 'add contact {who} with email name@example.com' first.")
                    return result
                address = found[0]["email"]
                label = f"{found[0]['name']} <{address}>"
            if address not in result.addresses:
                result.addresses.append(address)
                result.labels.append(label)
        return result

    def check(self, to, cc: str = "", attachments: list[str] | None = None) -> str:
        """'' if the mail can be sent, else what is missing. Asked before the user has to confirm."""
        if not self.configured():
            return NOT_SET_UP
        main = self.resolve(to)
        if main.problem or not main.addresses:
            return main.problem or "Who should I send it to?"
        copy = self.resolve(cc)
        if copy.problem:
            return copy.problem
        total = 0
        for a in attachments or []:
            p = Path(a).expanduser()
            if not p.is_file():
                return f"I can't find the attachment {a}."
            total += p.stat().st_size
        if total > MAX_ATTACHMENTS:
            return f"The attachments are too big for an e-mail ({total / 1e6:.0f} MB, the limit is {MAX_ATTACHMENTS / 1e6:.0f} MB)."
        return ""

    def preview(self, to, subject: str, body: str, cc: str = "", attachments=None) -> str:
        lines = [f"To: {', '.join(self.resolve(to).labels)}"]
        if cc:
            lines.append(f"CC: {', '.join(self.resolve(cc).labels)}")
        lines += [f"Subject: {subject}", "", body.strip()]
        if attachments:
            lines.append(f"\nAttachments: {', '.join(Path(a).name for a in attachments)}")
        return "\n".join(lines)

    def send(self, to, subject: str, body: str, cc: str = "", attachments: list[str] | None = None) -> str:
        problem = self.check(to, cc, attachments)
        if problem:
            return problem
        main, copy = self.resolve(to), self.resolve(cc)
        msg = EmailMessage()
        msg["From"] = cfg.EMAIL_ADDRESS
        msg["To"] = ", ".join(main.addresses)
        if copy.addresses:
            msg["Cc"] = ", ".join(copy.addresses)
        subject = re.sub(r"\s+", " ", subject or "").strip()        # a line break is not allowed in a subject
        msg["Subject"] = subject or "(no subject)"
        msg.set_content(body or "")
        for a in attachments or []:
            p = Path(a).expanduser()
            ctype, _ = mimetypes.guess_type(str(p))
            maintype, subtype = (ctype or "application/octet-stream").split("/", 1)
            msg.add_attachment(p.read_bytes(), maintype=maintype, subtype=subtype, filename=p.name)
        try:
            with self._smtp() as s:
                s.login(cfg.EMAIL_ADDRESS, cfg.EMAIL_APP_PASSWORD)
                refused = s.send_message(msg)
        except smtplib.SMTPAuthenticationError:
            return "The e-mail login failed. Check EMAIL_ADDRESS and the app password in .env."
        except (smtplib.SMTPException, OSError) as e:
            log.warning("Sending failed: %s", e)
            return f"The e-mail was not sent: {e}"
        self.memory.log_email(", ".join(main.addresses + copy.addresses), subject, body)
        if refused:
            return f"The e-mail was sent, but the server refused {', '.join(refused)}."
        return f"E-mail sent to {', '.join(main.labels)}."

    @staticmethod
    def _smtp() -> smtplib.SMTP:
        context = ssl.create_default_context()
        if cfg.SMTP_PORT == 465:
            return smtplib.SMTP_SSL(cfg.SMTP_HOST, cfg.SMTP_PORT, context=context, timeout=30)
        s = smtplib.SMTP(cfg.SMTP_HOST, cfg.SMTP_PORT, timeout=30)
        try:
            s.starttls(context=context)
        except Exception:
            s.close()
            raise
        return s

    # ------------------------------------------------------------------ inbox
    @staticmethod
    def _decode(value: str | None) -> str:
        if not value:
            return ""
        try:
            return re.sub(r"\s+", " ", str(make_header(decode_header(str(value))))).strip()
        except Exception:  # noqa: BLE001
            return str(value)

    @staticmethod
    def _text_of(part: email.message.Message) -> str:
        payload = part.get_payload(decode=True) or b""
        try:
            return payload.decode(part.get_content_charset() or "utf-8", "replace")
        except LookupError:                         # a character set Python has never heard of
            return payload.decode("utf-8", "replace")

    @classmethod
    def _body(cls, msg: email.message.Message) -> str:
        parts = [p for p in msg.walk() if not p.is_multipart() and p.get_content_disposition() != "attachment"]
        plain = next((p for p in parts if p.get_content_type() == "text/plain"), None)
        if plain is not None:
            text = cls._text_of(plain)
            if text.strip():
                return text
        html = next((p for p in parts if p.get_content_type() == "text/html"), None)
        return html_to_text(cls._text_of(html))[1] if html is not None else ""

    @staticmethod
    def _search(box: imaplib.IMAP4, unread_only: bool, text: str) -> list[bytes]:
        criteria = ["UNSEEN"] if unread_only else ["ALL"]
        if not text:
            _, data = box.search(None, *criteria)
        elif text.isascii():
            quoted = re.sub(r"[\r\n]+", " ", text).replace("\\", "\\\\").replace('"', '\\"')
            _, data = box.search(None, *criteria, "TEXT", f'"{quoted}"')
        else:                                       # Hindi etc. has to be sent as a "literal"
            box.literal = text.encode("utf-8")
            _, data = box.search("UTF-8", *criteria, "TEXT")
        return data[0].split() if data and data[0] else []

    def check_inbox(self, limit: int = 5, unread_only: bool = True, search: str = "") -> str:
        if not self.configured():
            return NOT_SET_UP
        limit = max(1, min(int(limit), 25))
        found = []
        try:
            with imaplib.IMAP4_SSL(cfg.IMAP_HOST, cfg.IMAP_PORT, ssl_context=ssl.create_default_context(), timeout=30) as box:
                box.login(cfg.EMAIL_ADDRESS, cfg.EMAIL_APP_PASSWORD)
                box.select("INBOX", readonly=True)
                ids = self._search(box, unread_only, search.strip())
                for i in ids[-limit:][::-1]:
                    _, data = box.fetch(i, f"(BODY.PEEK[]<0.{MAX_FETCH}>)")
                    raw = next((d[1] for d in data or [] if isinstance(d, tuple)), None)
                    if raw is None:                 # deleted a moment ago
                        continue
                    msg = email.message_from_bytes(raw)
                    name, address = parseaddr(self._decode(msg.get("From")))
                    found.append({"from": name or address or "unknown sender", "address": address,
                                  "subject": self._decode(msg.get("Subject")) or "(no subject)",
                                  "date": msg.get("Date", ""), "body": re.sub(r"\s+", " ", self._body(msg)).strip()[:3000]})
        except imaplib.IMAP4.error as e:
            return f"Couldn't log in to the mailbox: {e}"
        except OSError as e:
            return f"Couldn't reach the mail server: {e}"
        self._inbox_cache = found
        kind = "unread e-mail" if unread_only else "e-mail"
        about = f" about '{search}'" if search else ""
        if not found:
            return f"No {kind}s{about}."
        lines = [f"You have {len(ids)} {kind}{'s' * (len(ids) != 1)}{about}. Latest {len(found)}:"]
        lines += [f"{n}. From {m['from']}: {m['subject']}" for n, m in enumerate(found, 1)]
        return "\n".join(lines)

    def read(self, number: int = 1) -> str:
        if not self._inbox_cache:
            answer = self.check_inbox(limit=5, unread_only=False)
            if not self._inbox_cache:
                return answer
        if not 1 <= int(number) <= len(self._inbox_cache):
            return f"I only have e-mails 1 to {len(self._inbox_cache)} from the last check."
        m = self._inbox_cache[int(number) - 1]
        return f"E-mail from {m['from']} <{m['address']}>, {m['date']}, subject: {m['subject']}.\n\n{m['body'] or '(no text)'}"
