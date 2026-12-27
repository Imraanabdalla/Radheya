"""Anthropic Claude via the Messages API (REST)."""

from __future__ import annotations

import copy

from llm.base import LLMError, LLMResponse, Provider, ToolCall


class AnthropicProvider(Provider):
    API_VERSION = "2023-06-01"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._effort_ok = True       # older models reject the effort setting; learnt from the first answer

    def _headers(self) -> dict:
        return {"x-api-key": self.api_key, "anthropic-version": self.API_VERSION, "content-type": "application/json"}

    def convert_messages(self, messages: list[dict]) -> tuple[str, list[dict]]:
        system_parts, out = [], []

        def push(role: str, blocks: list[dict]):
            if out and out[-1]["role"] == role:
                out[-1]["content"].extend(blocks)
            else:
                out.append({"role": role, "content": blocks})

        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(m["content"])
            elif role == "user":
                blocks = []
                for img in m.get("images") or []:
                    blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": img}})
                blocks.append({"type": "text", "text": m.get("content") or "(empty)"})
                push("user", blocks)
            elif role == "assistant":
                raw = self._own_raw(m)
                if isinstance(raw, list) and raw:
                    push("assistant", copy.deepcopy(raw))      # unchanged, thinking blocks included
                    continue
                blocks = []
                if m.get("content"):
                    blocks.append({"type": "text", "text": m["content"]})
                for tc in m.get("tool_calls") or []:
                    blocks.append({"type": "tool_use", "id": tc.id, "name": tc.name, "input": tc.args})
                if blocks:
                    push("assistant", blocks)
            elif role == "tool":
                block = {"type": "tool_result", "tool_use_id": m["tool_call_id"], "content": m["content"] or "(no output)"}
                if not m.get("ok", True):
                    block["is_error"] = True
                push("user", [block])
        if out and out[0]["role"] != "user":
            out.insert(0, {"role": "user", "content": [{"type": "text", "text": "(conversation continues)"}]})
        return "\n\n".join(system_parts), out

    def chat(self, messages, tools=None, max_tokens=16000) -> LLMResponse:
        system, msgs = self.convert_messages(messages)
        # Thinking counts towards max_tokens, so a small limit would cut answers off.
        payload: dict = {"model": self.model, "max_tokens": max_tokens, "messages": msgs}
        if system:
            payload["system"] = [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
        if tools:
            payload["tools"] = [
                {"name": t["name"], "description": t["description"], "input_schema": t["parameters"]} for t in tools
            ]
            # The tool list is long and never changes, so let the API cache it.
            payload["tools"][-1]["cache_control"] = {"type": "ephemeral"}
        if self._effort_ok:
            payload["output_config"] = {"effort": "low"}      # quick answers for a voice assistant
        url = f"{self.spec.base_url}/messages"
        try:
            data = self._post(url, payload, self._headers())
        except LLMError as e:
            if not (self._effort_ok and e.status == 400 and "effort" in str(e).lower()):
                raise
            self._effort_ok = False
            payload.pop("output_config")
            data = self._post(url, payload, self._headers())

        content = data.get("content") or []
        stop = str(data.get("stop_reason") or "")
        text_parts = [b.get("text", "") for b in content if b.get("type") == "text"]
        calls = [ToolCall(b["id"], b["name"], b.get("input") or {}) for b in content if b.get("type") == "tool_use"]
        text = "\n".join(t for t in text_parts if t).strip()
        if stop == "refusal":
            return LLMResponse(text, provider=self.name, model=self.model, stop="refusal")
        if stop in ("max_tokens", "model_context_window_exceeded"):
            # A tool call at the end may be incomplete, so it must not run.
            if not text:
                raise LLMError(f"{self.spec.label}: the answer was cut off", retryable=True)
            return LLMResponse(text, provider=self.name, model=self.model, stop="length")
        return LLMResponse(text, calls, raw=content, provider=self.name, model=self.model)

    def list_models(self) -> list[str]:
        data = self._get(f"{self.spec.base_url}/models?limit=100", self._headers())
        return [m["id"] for m in data.get("data", [])]
