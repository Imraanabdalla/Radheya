"""
LLMManager: picks the active model, falls back to others when one fails,
supports models without native tool calling, one-off "ask <model>" questions
and "compare all models".

How one question is answered:
  1. The active provider's model is asked.
  2. If that model is overloaded, or has not answered after LLM_BACKUP_AFTER seconds,
     the provider's backup model (if it has one) is asked too; the first answer wins.
     A model that let us down is skipped for a few minutes.
  3. If the provider fails altogether, the next available one in FALLBACK_ORDER is tried.
Other providers are only looked at when they are needed, so a normal question never
waits for "is Ollama running?" checks.
"""

from __future__ import annotations

import json
import queue
import re
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, Iterator
from urllib.parse import urlsplit

import requests

from config.settings import (LLM_BACKUP_AFTER, PROVIDERS, ProviderSpec, provider_api_key, provider_backup_model,
                             provider_default_model, resolve_provider_name)
from llm.anthropic_provider import AnthropicProvider
from llm.base import LLMCancelled, LLMError, LLMResponse, Provider, ToolCall, ToolsUnsupported, new_call_id
from llm.gemini_provider import GeminiProvider
from llm.openai_compat import OpenAICompatProvider
from llm.openai_responses import OpenAIResponsesProvider
from utils.logger import get_logger

__all__ = ["LLMManager", "resolve_provider_name"]

log = get_logger("llm.manager")

_KIND = {"openai": OpenAICompatProvider, "responses": OpenAIResponsesProvider,
         "anthropic": AnthropicProvider, "gemini": GeminiProvider}

LOCAL_CHECK_TTL = 30          # seconds a "local server is (not) running" result is trusted
COOLDOWN_START = 180          # a failing model is skipped this long, doubling up to COOLDOWN_MAX
COOLDOWN_MAX = 3600


class LLMManager:
    def __init__(self, memory, on_status: Callable[[str], None] | None = None):
        self.memory = memory
        self.on_status = on_status or (lambda s: None)
        self._cache: dict[tuple[str, str], Provider] = {}
        self._local_ok: dict[str, tuple[bool, float]] = {}
        self._cooldown: dict[tuple[str, str], tuple[float, float]] = {}   # (provider, model) -> (until, length)
        self._prompted: set[str] = set()   # "provider:model" pairs that need prompted tool mode
        self._lock = threading.Lock()

    # ------------------------------------------------------------ selection
    def model_for(self, name: str) -> str:
        return str(self.memory.get_setting(f"model.{name}", "") or "") or provider_default_model(PROVIDERS[name])

    def provider(self, name: str, model: str | None = None) -> Provider:
        spec = PROVIDERS[name]
        model = model or self.model_for(name)
        with self._lock:
            p = self._cache.get((name, model))
            if p is None:
                p = _KIND[spec.kind](spec, provider_api_key(spec), model)
                self._cache[(name, model)] = p
        return p

    # --------------------------------------------------------- availability
    def _local_reachable(self, spec: ProviderSpec) -> bool:
        cached = self._local_ok.get(spec.name)
        if cached and time.monotonic() - cached[1] < LOCAL_CHECK_TTL:
            return cached[0]
        ok = self._probe(spec)
        self._local_ok[spec.name] = (ok, time.monotonic())
        return ok

    @staticmethod
    def _probe(spec: ProviderSpec) -> bool:
        if not spec.base_url:
            return False
        url = urlsplit(spec.base_url)
        host, port = url.hostname or "", url.port or (443 if url.scheme == "https" else 80)
        on_this_pc = host in ("localhost", "127.0.0.1", "::1")
        # A closed port on this PC takes Windows two seconds to report, but an open one
        # answers within a millisecond, so a short knock is enough.
        for address in (("127.0.0.1", "::1") if host == "localhost" else (host,)):
            try:
                socket.create_connection((address, port), timeout=0.25 if on_this_pc else 1.0).close()
                break
            except OSError:
                continue
        else:
            return False
        try:
            path = f"{spec.base_url.rsplit('/v1', 1)[0]}/api/tags" if spec.name == "ollama" \
                else f"{spec.base_url.rstrip('/')}/models"
            r = requests.get(path, timeout=(1.0, 2.0))
            # Any web server can listen on these ports; only a model list proves it is an AI server.
            return r.ok and isinstance(r.json(), dict) and any(k in r.json() for k in ("models", "data"))
        except (requests.RequestException, ValueError):
            return False

    def is_available(self, name: str) -> bool:
        spec = PROVIDERS.get(name)
        if not spec:
            return False
        if spec.key_env and provider_api_key(spec):
            return bool(spec.base_url)
        return spec.local and self._local_reachable(spec)

    def refresh(self) -> None:
        """Forget what we know about keys, local servers and failing models."""
        self._local_ok.clear()
        self._cooldown.clear()
        with self._lock:
            self._cache.clear()

    def status(self) -> list[dict]:
        """For the UI: every provider with configured/available flags."""
        specs = [s for s in PROVIDERS.values() if s.base_url]
        with ThreadPoolExecutor(max_workers=len(specs)) as pool:      # local checks side by side
            available = list(pool.map(lambda s: self.is_available(s.name), specs))
        return [{
            "name": s.name, "label": s.label, "model": self.model_for(s.name), "local": s.local,
            "has_key": bool(provider_api_key(s)) if s.key_env and not s.local else None, "available": ok,
        } for s, ok in zip(specs, available)]

    def fallback_order(self) -> list[str]:
        order = [p.strip() for p in str(self.memory.get_setting("fallback_order")).split(",") if p.strip() in PROVIDERS]
        return order + [n for n in PROVIDERS if n not in order]

    def active_name(self) -> str | None:
        chosen = str(self.memory.get_setting("provider") or "auto")
        if chosen in PROVIDERS:
            return chosen
        for name in self.fallback_order():
            if self.is_available(name):
                return name
        return None

    def has_any(self) -> bool:
        """Is there at least one model that could answer?"""
        return next(self._candidates(), None) is not None

    def set_active(self, name: str, model: str | None = None) -> str:
        if name != "auto" and name not in PROVIDERS:
            raise ValueError(f"Unknown provider '{name}'")
        self.memory.set_setting("provider", name)
        if model and name != "auto":
            self.memory.set_setting(f"model.{name}", model)
        return name

    def describe_active(self) -> str:
        name = self.active_name()
        if not name:
            return "no AI model (offline commands only)"
        return f"{PROVIDERS[name].label} · {self.model_for(name)}"

    # ------------------------------------------------- which model to ask next
    def _cooling(self, name: str, model: str) -> bool:
        until, _ = self._cooldown.get((name, model), (0.0, 0.0))
        return time.monotonic() < until

    def _let_down(self, name: str, model: str, retry_after: float = 0) -> None:
        _, last = self._cooldown.get((name, model), (0.0, 0.0))
        length = min(COOLDOWN_MAX, max(last * 2, COOLDOWN_START, retry_after))
        self._cooldown[(name, model)] = (time.monotonic() + length, length)

    def _models(self, name: str) -> list[str]:
        """The chosen model and its backup, with models that just failed at the end."""
        models = [self.model_for(name)]
        backup = provider_backup_model(PROVIDERS[name])
        if backup and backup not in models:
            models.append(backup)
        return sorted(models, key=lambda m: self._cooling(name, m))

    def _candidates(self, only: str | None = None) -> Iterator[str]:
        """Providers in the order to try them. Lazy: later ones are only checked when reached."""
        if only:
            yield only
            return
        chosen = str(self.memory.get_setting("provider") or "auto")
        order = [chosen] if chosen in PROVIDERS else []
        order += [n for n in self.fallback_order() if n not in order]
        later = []
        for name in order:
            if all(self._cooling(name, m) for m in self._models(name)):
                later.append(name)
            elif self.is_available(name):
                yield name
        yield from (n for n in later if self.is_available(n))

    # ----------------------------------------------------------------- chat
    def chat(self, messages: list[dict], tools: list[dict] | None = None, tool_catalog: str = "",
             only: str | None = None, prefer: tuple[str, str] | None = None,
             cancel: threading.Event | None = None) -> LLMResponse:
        """
        Ask the active provider, then the fallbacks. Raises LLMError if all fail.

        prefer: (provider, model) that answered the previous step of this task. It goes
                first, because switching models halfway loses the reasoning so far.
        cancel: set it to give up waiting at once (raises LLMCancelled).
        """
        errors: list[str] = []
        tried: set[str] = set()

        def attempt(name: str, models: list[str]) -> LLMResponse | None:
            tried.add(name)
            try:
                return self._ask_provider(name, models, messages, tools, tool_catalog, cancel)
            except LLMCancelled:
                raise
            except LLMError as e:
                log.warning("Provider %s failed: %s", name, e)
                errors.append(str(e))
                return None

        if prefer and not only:
            name, model = prefer
            resp = attempt(name, [model] + [m for m in self._models(name) if m != model])
            if resp:
                return resp
        for name in self._candidates(only):
            if name in tried:
                continue
            if errors:
                self.on_status(f"{errors[-1].split(':')[0]} did not answer. Trying {PROVIDERS[name].label}…")
            resp = attempt(name, self._models(name))
            if resp:
                return resp
        if not errors:
            raise LLMError("No AI model is ready. Add an API key to .env or start Ollama.")
        raise LLMError(errors[0] if len(errors) == 1 else "None of the AI models answered. " + " | ".join(errors[:3]))

    def _ask_provider(self, name: str, models: list[str], messages, tools, tool_catalog,
                      cancel: threading.Event | None) -> LLMResponse:
        """Ask the first model; add the next one when it fails or takes too long. First answer wins."""
        answers: queue.Queue = queue.Queue()

        def work(model: str, more_to_try: bool):
            try:
                p = self.provider(name, model)
                p.max_retries = 0 if more_to_try else 2
                answers.put((model, self._chat_one(p, messages, tools, tool_catalog), None))
            except LLMError as e:
                answers.put((model, None, e))
            except Exception as e:  # noqa: BLE001 - a surprise in one provider must not end the app
                log.exception("Unexpected error from %s:%s", name, model)
                answers.put((model, None, LLMError(f"{PROVIDERS[name].label}: {e.__class__.__name__}: {e}")))

        waiting: list[str] = []
        todo = list(models)
        last_error: LLMError | None = None
        next_start = 0.0
        while todo or waiting:
            if cancel is not None and cancel.is_set():
                raise LLMCancelled("Stopped.")
            now = time.monotonic()
            if todo and (not waiting or (LLM_BACKUP_AFTER and now >= next_start)):
                model = todo.pop(0)
                if waiting or last_error:
                    self.on_status(f"{PROVIDERS[name].label} is busy, so I'm also asking {model}…")
                waiting.append(model)
                next_start = now + LLM_BACKUP_AFTER
                threading.Thread(target=work, args=(model, bool(todo)), daemon=True, name=f"llm-{model}").start()
            try:
                model, resp, error = answers.get(timeout=0.05)
            except queue.Empty:
                continue
            waiting.remove(model)
            if resp is not None:
                self._cooldown.pop((name, model), None)
                for slow in waiting:
                    log.info("%s:%s was slower than its backup %s", name, slow, model)
                    self._let_down(name, slow)
                return resp
            last_error = error
            if error.retryable:
                self._let_down(name, model, error.retry_after)
            if error.status in (400, 401, 402):      # a bad key or request fails the same way for every model
                break
        raise last_error or LLMError(f"{PROVIDERS[name].label}: no answer")

    def _chat_one(self, p: Provider, messages, tools, tool_catalog) -> LLMResponse:
        if tools and p.origin in self._prompted:
            resp = self._prompted_chat(p, messages, tools, tool_catalog)
        else:
            try:
                resp = p.chat(messages, tools)
            except ToolsUnsupported:
                log.info("%s has no native tools; switching to prompted tool mode", p.origin)
                self._prompted.add(p.origin)
                resp = self._prompted_chat(p, messages, tools, tool_catalog)
        # After a tool has run, silence means "done". Otherwise an empty reply is a failure.
        after_tool = bool(messages) and messages[-1]["role"] == "tool"
        if not resp.text and not resp.tool_calls and not resp.stop and not after_tool:
            raise LLMError(f"{p.spec.label}: the model sent an empty answer", retryable=True)
        return resp

    # ------------------------------------------ prompted tools (small local models)
    @staticmethod
    def _to_plain(messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            if m["role"] == "assistant" and m.get("tool_calls"):
                calls = [{"tool": tc.name, "arguments": tc.args} for tc in m["tool_calls"]]
                out.append({"role": "assistant", "content": json.dumps(calls[0] if len(calls) == 1 else calls)})
            elif m["role"] == "tool":
                out.append({"role": "user", "content": f"[Result of {m.get('name', 'tool')}]: {m['content']}"})
            else:
                out.append({k: v for k, v in m.items() if k in ("role", "content", "images")})
        return out

    def _prompted_chat(self, p: Provider, messages: list[dict], tools: list[dict] | None, catalog: str) -> LLMResponse:
        guide = (
            "\n\nYou can operate the user's computer with these tools:\n" + catalog +
            '\n\nTo use a tool reply with ONLY one JSON object, e.g. {"tool": "open_app", "arguments": {"name": "notepad"}} '
            "— no other text. After you get the result, answer the user briefly in plain language. "
            "If no tool is needed, just answer."
        )
        msgs = self._to_plain(messages)
        if msgs and msgs[0]["role"] == "system":
            msgs[0] = {"role": "system", "content": msgs[0]["content"] + guide}
        else:
            msgs.insert(0, {"role": "system", "content": guide})
        resp = p.chat(msgs, None)
        calls = self._extract_json_calls(resp.text, {t["name"] for t in tools or []})
        if calls:
            return LLMResponse("", calls, provider=resp.provider, model=resp.model)
        return resp

    @staticmethod
    def _extract_json_calls(text: str, known: set[str]) -> list[ToolCall]:
        """Find {"tool": ..., "arguments": {...}} in a reply. Other JSON is left alone: it is just an answer."""
        if not text or "{" not in text:
            return []
        decoder = json.JSONDecoder()
        calls: list[ToolCall] = []
        pos = text.find("{")
        while pos != -1:
            try:
                obj, end = decoder.raw_decode(text, pos)
            except ValueError:
                pos = text.find("{", pos + 1)
                continue
            fn = obj.get("function")
            if isinstance(fn, dict):                       # {"function": {"name": ..., "arguments": ...}}
                obj = fn
            name = obj.get("tool") or obj.get("name") or obj.get("function")
            if isinstance(name, str) and name in known:
                args = next((obj[k] for k in ("arguments", "args", "parameters") if isinstance(obj.get(k), dict)), {})
                calls.append(ToolCall(new_call_id(), name, args))
            pos = text.find("{", end)
        return calls

    # ------------------------------------------------------------- one-offs
    def ask(self, prompt: str, system: str = "", provider: str | None = None, images: list[str] | None = None,
            cancel: threading.Event | None = None) -> LLMResponse:
        msgs = []
        if system:
            msgs.append({"role": "system", "content": system})
        user = {"role": "user", "content": prompt}
        if images:
            user["images"] = images
        msgs.append(user)
        resp = self.chat(msgs, None, only=provider, cancel=cancel)
        if resp.stop == "refusal" and not resp.text:
            resp.text = f"{PROVIDERS[resp.provider].label} declined to answer that."
        return resp

    def compare(self, prompt: str, system: str = "", max_models: int = 6,
                cancel: threading.Event | None = None) -> list[dict]:
        """Ask every available model the same question in parallel."""
        ready = {s["name"] for s in self.status() if s["available"]}
        names = [n for n in self.fallback_order() if n in ready][:max_models]
        if not names:
            return []
        with ThreadPoolExecutor(max_workers=len(names)) as pool:
            futures = [pool.submit(self._timed_ask, n, prompt, system, cancel) for n in names]
            results = [f.result() for f in as_completed(futures)]
        return sorted(results, key=lambda r: names.index(r["provider"]))

    def _timed_ask(self, name: str, prompt: str, system: str, cancel: threading.Event | None) -> dict:
        t0 = time.monotonic()
        model, ok = self.model_for(name), True
        try:
            r = self.ask(prompt, system, provider=name, cancel=cancel)
            text, model = r.text, r.model
        except LLMError as e:
            text, ok = str(e), False
        except Exception as e:  # noqa: BLE001 - one broken provider must not spoil the comparison
            log.exception("Comparison with %s failed", name)
            text, ok = f"{e.__class__.__name__}: {e}", False
        return {"provider": name, "label": PROVIDERS[name].label, "model": model, "text": text,
                "seconds": round(time.monotonic() - t0, 1), "ok": ok}

    def list_models(self, name: str) -> list[str]:
        return self.provider(name).list_models()
