"""
Safe download of web pages.

The address may come from the AI, which may have got it from a page or an e-mail. So a page
can only be read from the public internet, never from this computer or the local network
(a router's admin page, a cloud server's secrets at 169.254.169.254 ...). The check is made
on the real connection, before anything is sent, so redirects and tricky DNS names can't get
around it. RADHEYA_ALLOW_PRIVATE_URLS=1 switches it off.
"""

from __future__ import annotations

import io
import ipaddress
import re
from html.parser import HTMLParser
from urllib.parse import urlsplit

import requests
from requests.adapters import HTTPAdapter
from urllib3 import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.connection import HTTPConnection, HTTPSConnection

from config import settings as cfg

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Radheya/2.2"}
TIMEOUT = (8, 20)                 # connect, read
MAX_BYTES = 8_000_000


class PageError(Exception):
    """Could not read the page; the message is meant for the user."""


class _PrivateAddress(ValueError):
    pass


def _is_public(ip: str) -> bool:
    address = ipaddress.ip_address(ip.partition("%")[0])
    address = getattr(address, "ipv4_mapped", None) or address
    return address.is_global and not address.is_multicast


def _only_public(sock):
    ip = sock.getpeername()[0]
    if _is_public(ip):
        return sock
    sock.close()
    raise _PrivateAddress(ip)


class _PublicHTTP(HTTPConnection):
    def _new_conn(self):
        return _only_public(super()._new_conn())


class _PublicHTTPS(HTTPSConnection):
    def _new_conn(self):
        return _only_public(super()._new_conn())


class _HTTPPool(HTTPConnectionPool):
    ConnectionCls = _PublicHTTP


class _HTTPSPool(HTTPSConnectionPool):
    ConnectionCls = _PublicHTTPS


class _PublicOnlyAdapter(HTTPAdapter):
    def init_poolmanager(self, *args, **kwargs):
        super().init_poolmanager(*args, **kwargs)
        self.poolmanager.pool_classes_by_scheme = {"http": _HTTPPool, "https": _HTTPSPool}


class TextExtractor(HTMLParser):
    _SKIP = {"script", "style", "noscript", "nav", "footer", "header", "svg", "template"}
    _BREAK = {"p", "br", "li", "h1", "h2", "h3", "h4", "div", "tr", "section", "article"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.title = ""
        self._skip: list[str] = []
        self._in_title = False

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip.append(tag)
        elif tag == "title" and not self.title:
            self._in_title = True
        elif tag in self._BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._skip:                          # also closes tags the page forgot to close
            del self._skip[self._skip.index(tag):]
        elif tag == "title":
            self._in_title = False

    def handle_data(self, data):
        if self._in_title:
            self.title += data
        elif not self._skip:
            self.parts.append(data)

    @property
    def text(self) -> str:
        return re.sub(r"\n\s*\n+", "\n", re.sub(r"[ \t\xa0]+", " ", "".join(self.parts))).strip()


def html_to_text(html: str) -> tuple[str, str]:
    """Returns (title, readable text)."""
    p = TextExtractor()
    p.feed(html)
    p.close()
    return re.sub(r"\s+", " ", p.title).strip(), p.text


def _decode(body: bytes, header: str) -> str:
    named = re.search(r"charset=[\"']?([\w-]+)", header, re.I) or re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", body[:4096], re.I)
    name = named.group(1) if named else "utf-8"
    try:
        return body.decode(name.decode() if isinstance(name, bytes) else name, "replace")
    except LookupError:
        return body.decode("utf-8", "replace")


def read_page(url: str) -> tuple[str, str, str]:
    """Returns (title, text, final address). Raises PageError."""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    if not re.match(r"^https?://", url, re.I):
        raise PageError("I can only read http and https pages.")
    session = requests.Session()
    session.max_redirects = 6
    try:
        if not cfg.ALLOW_PRIVATE_URLS:
            session.mount("http://", _PublicOnlyAdapter())
            session.mount("https://", _PublicOnlyAdapter())
            host = urlsplit(url).hostname or ""
            if re.fullmatch(r"[\d.]+|.*:.*", host) and not _is_public(host):       # refuse without knocking first
                raise _PrivateAddress(host)
        with session, session.get(url, headers=UA, timeout=TIMEOUT, stream=True) as r:
            r.raise_for_status()
            kind = r.headers.get("Content-Type", "").lower()
            body = bytearray()
            for chunk in r.iter_content(65536):
                body += chunk
                if len(body) > MAX_BYTES:
                    break
            final = r.url
    except _PrivateAddress:
        raise PageError("That address is on this computer or the local network, so I won't open it.") from None
    except requests.HTTPError as e:
        raise PageError(f"The website answered with an error ({e.response.status_code}).") from None
    except requests.Timeout:
        raise PageError("The website took too long to answer.") from None
    except (requests.RequestException, UnicodeError, ValueError):
        raise PageError("I couldn't open that page. Check the address and your internet connection.") from None
    if "pdf" in kind or bytes(body[:5]) == b"%PDF-":
        try:
            from pypdf import PdfReader

            pages = PdfReader(io.BytesIO(bytes(body))).pages
            return "", "\n".join(p.extract_text() or "" for p in pages[:30]).strip(), final
        except Exception:  # noqa: BLE001 - incomplete, protected or damaged file
            raise PageError("That is a PDF I couldn't read.") from None
    if kind and not re.search(r"text/|html|json|xml", kind):
        raise PageError(f"That address is not a readable page ({kind.partition(';')[0]}).")
    text = _decode(bytes(body), kind)
    if "html" in kind or "<html" in text[:2000].lower():
        title, text = html_to_text(text)
        return title, text, final
    return "", text.strip(), final
