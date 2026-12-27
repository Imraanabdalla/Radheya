"""
Provider-neutral chat interface.

Internal message format (what the assistant builds):
  {"role": "system",    "content": str}
  {"role": "user",      "content": str, "images": [base64_png, ...]}      # images optional
  {"role": "assistant", "content": str, "tool_calls": [ToolCall], "raw": ..., "origin": "provider:model"}
  {"role": "tool",      "tool_call_id": str, "name": str, "content": str, "ok": bool}
Each provider converts this to its own wire format.

"raw" is the untouched assistant turn as the provider sent it. Reasoning models want
it back unchanged between two steps of the same task, and only the model that wrote
it can read it, so it is only used when "origin" matches.
"""

from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import requests

from config.settings import HTTP_TIMEOUT, ProviderSpec
from utils.logger import get_logger

log = get_logger("llm")

CONNECT_TIMEOUT = 8
RETRY_STATUS = {408, 429, 500, 502, 503, 504, 529}


class LLMError(Exception):
    """Any provider failure (network, auth, quota, bad request)."""

    def __init__(self, message: str, *, status: int | None = None, retryable: bool = False, retry_after: float = 0):
        super().__init__(message)
        self.status = status
        self.retryable = retryable        # temporary: another try or another model may work
        self.retry_after = retry_after


class ToolsUnsupported(LLMError):
    """The selected model cannot do native function calling."""


class LLMCancelled(LLMError):
    """The user said stop while the model was still thinking."""


@dataclass
class ToolCall:
    id: str
    name: str
    args: dict
    error: str = ""          # set when the model sent arguments that cannot be read


@dataclass
class LLMResponse:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: Any = None          # provider-native assistant turn (kept for multi-step tool loops)
    provider: str = ""
    model: str = ""
    stop: str = ""           # "" = normal, "length" = cut off, "refusal" = declined

    @property
    def origin(self) -> str:
        return f"{self.provider}:{self.model}"


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:16]


_THINK_RE = re.compile(r"<think(?:ing)?>.*?</think(?:ing)?>", re.S | re.I)
_THINK_CLOSE_RE = re.compile(r"^.*</think(?:ing)?>", re.S | re.I)      # opening tag was swallowed
_THINK_OPEN_RE = re.compile(r"<think(?:ing)?>.*$", re.S | re.I)        # answer cut off while thinking


def strip_thinking(text: str | None) -> str:
    text = _THINK_RE.sub("", text or "")
    text = _THINK_CLOSE_RE.sub("", text)
    return _THINK_OPEN_RE.sub("", text).strip()


def _shorten(text: str, limit: int = 300) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Provider:
    """Base class. Subclasses implement chat() and list_models()."""

    def __init__(self, spec: ProviderSpec, api_key: str, model: str):
        self.spec = spec
        self.api_key = api_key
        self.model = model
        self.max_retries = 1
        self.session = requests.Session()

    @property
    def name(self) -> str:
        return self.spec.name

    @property
    def origin(self) -> str:
        return f"{self.spec.name}:{self.model}"

    def chat(self, messages: list[dict], tools: list[dict] | None = None, max_tokens: int = 16000) -> LLMResponse:
        raise NotImplementedError

    def list_models(self) -> list[str]:
        return []

    def is_configured(self) -> bool:
        return bool(self.api_key) or self.spec.local

    def _own_raw(self, message: dict):
        """The provider-native turn, if this very model wrote it."""
        return message.get("raw") if message.get("origin") == self.origin else None

    # ----------------------------------------------------------------- http
    def _post(self, url: str, payload: dict, headers: dict, timeout: float = HTTP_TIMEOUT) -> dict:
        attempt = 0
        while True:
            try:
                return self._post_once(url, payload, headers, timeout)
            except LLMError as e:
                # A read timeout has already cost the user a long wait: don't repeat it here.
                wait = max(e.retry_after, 0.8 * 2 ** attempt)
                if not e.retryable or e.status is None or attempt >= self.max_retries or wait > 6:
                    raise
                log.info("%s: status %s, trying again in %.1fs", self.origin, e.status, wait)
                time.sleep(wait)
                attempt += 1

    def _post_once(self, url: str, payload: dict, headers: dict, timeout: float) -> dict:
        try:
            r = self.session.post(url, json=payload, headers=headers, timeout=(CONNECT_TIMEOUT, timeout))
        except requests.exceptions.Timeout as e:
            raise LLMError(f"{self.spec.label}: no answer in time", retryable=True) from e
        except requests.exceptions.ConnectionError as e:
            hint = " Is the local server running?" if self.spec.local else " Check the internet connection."
            raise LLMError(f"{self.spec.label}: cannot connect.{hint}", retryable=True) from e
        except requests.exceptions.RequestException as e:
            raise LLMError(f"{self.spec.label}: request failed ({e.__class__.__name__})") from e
        if r.status_code >= 400:
            raise self._error_from_response(r)
        try:
            data = r.json()
        except ValueError as e:
            raise LLMError(f"{self.spec.label}: the answer was not valid JSON", retryable=True) from e
        if not isinstance(data, dict):
            raise LLMError(f"{self.spec.label}: unexpected answer {_shorten(str(data), 120)}")
        return data

    def _get(self, url: str, headers: dict, timeout: float = 15) -> dict:
        try:
            r = self.session.get(url, headers=headers, timeout=(CONNECT_TIMEOUT, timeout))
        except requests.exceptions.RequestException as e:
            raise LLMError(f"{self.spec.label}: cannot connect ({e.__class__.__name__})", retryable=True) from e
        if r.status_code >= 400:
            raise self._error_from_response(r)
        try:
            data = r.json()
        except ValueError as e:
            raise LLMError(f"{self.spec.label}: the answer was not valid JSON") from e
        return data if isinstance(data, dict) else {"data": data}

    def _error_from_response(self, r: requests.Response) -> LLMError:
        try:
            body = r.json()
            if isinstance(body, list):                      # Gemini sometimes wraps the error in a list
                body = body[0] if body else {}
            err = body.get("error", body) if isinstance(body, dict) else body
            msg = (err.get("message") or str(err)) if isinstance(err, dict) else str(err)
        except ValueError:
            msg = r.text
        msg = _shorten(msg or r.reason or "unknown error")
        low = msg.lower()
        code = r.status_code
        info = {"status": code, "retryable": code in RETRY_STATUS, "retry_after": self._retry_after(r)}
        if code in (400, 404, 422) and "tool" in low and ("support" in low or "not enabled" in low):
            return ToolsUnsupported(f"{self.spec.label} model '{self.model}' does not support tools", status=code)
        if code in (401, 403) or (code == 400 and "api key" in low):
            key = f" Check {self.spec.key_env} in .env." if self.spec.key_env else ""
            return LLMError(f"{self.spec.label}: the API key was not accepted ({msg}).{key}", status=401)
        if code == 402:
            return LLMError(f"{self.spec.label}: no credit left on this account ({msg})", status=code)
        if code == 429:
            return LLMError(f"{self.spec.label}: rate limit or quota reached ({msg})", **info)
        if code == 404:
            return LLMError(f"{self.spec.label}: model '{self.model}' was not found ({msg})", status=code)
        if code in RETRY_STATUS:
            return LLMError(f"{self.spec.label}: the service is busy right now ({code}: {msg})", **info)
        return LLMError(f"{self.spec.label} error {code}: {msg}", status=code)

    @staticmethod
    def _retry_after(r: requests.Response) -> float:
        try:
            return max(0.0, float(r.headers.get("Retry-After", 0)))
        except (TypeError, ValueError):       # it may also be a date; our own back-off is fine then
            return 0.0
