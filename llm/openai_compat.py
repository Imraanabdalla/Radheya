"""
OpenAI-compatible Chat Completions provider.
Covers: Ollama (local Qwen / Llama / Kimi cloud tags), LM Studio, Moonshot Kimi,
Alibaba Qwen (DashScope), DeepSeek, Groq, OpenRouter, any custom server.
OpenAI itself uses llm/openai_responses.py.
"""

from __future__ import annotations

import json

from llm.base import LLMError, LLMResponse, Provider, ToolCall, new_call_id, strip_thinking

# Reasoning models want these back, exactly as sent, while a tool task is running.
_ECHO_FIELDS = ("reasoning_content", "reasoning_details")


def parse_arguments(raw) -> tuple[dict, str]:
    """Tool arguments arrive as a JSON string. Returns (args, error)."""
    if isinstance(raw, dict):
        return raw, ""
    if not raw or not str(raw).strip():
        return {}, ""
    try:
        value = json.loads(raw)
        if isinstance(value, str):          # some small models encode twice
            value = json.loads(value)
    except (TypeError, ValueError):
        return {}, "the arguments were not valid JSON"
    return (value, "") if isinstance(value, dict) else ({}, "the arguments must be a JSON object")


class OpenAICompatProvider(Provider):
    def _headers(self) -> dict:
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
        if self.spec.name == "openrouter":
            h["X-Title"] = "Radheya"
        return h

    def convert_messages(self, messages: list[dict]) -> list[dict]:
        out = []
        for m in messages:
            role = m["role"]
            if role == "user" and m.get("images"):
                parts = [{"type": "text", "text": m.get("content", "")}]
                for img in m["images"]:
                    parts.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{img}"}})
                out.append({"role": "user", "content": parts})
            elif role == "assistant" and m.get("tool_calls"):
                msg = {
                    "role": "assistant",
                    "content": m.get("content") or None,
                    "tool_calls": [
                        {"id": tc.id, "type": "function",
                         "function": {"name": tc.name, "arguments": json.dumps(tc.args, ensure_ascii=False)}}
                        for tc in m["tool_calls"]
                    ],
                }
                msg.update(self._own_raw(m) or {})
                out.append(msg)
            elif role == "tool":
                out.append({"role": "tool", "tool_call_id": m["tool_call_id"], "name": m.get("name", ""),
                            "content": m["content"]})
            else:
                out.append({"role": role, "content": m.get("content", "")})
        return out

    def chat(self, messages, tools=None, max_tokens=16000) -> LLMResponse:
        payload: dict = {"model": self.model, "messages": self.convert_messages(messages)}
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
            payload["tool_choice"] = "auto"
        if self.spec.local:
            payload["stream"] = False
        if self.spec.name == "deepseek":
            # With thinking on, DeepSeek needs the reasoning of every earlier turn sent back.
            # Off is also what you want from a voice assistant: the answer comes much sooner.
            payload["thinking"] = {"type": "disabled"}
        data = self._post(f"{self.spec.base_url.rstrip('/')}/chat/completions", payload, self._headers(),
                          timeout=180 if self.spec.local else 90)
        try:
            choice = data["choices"][0]
            msg = choice["message"]
        except (KeyError, IndexError, TypeError) as e:
            detail = (data.get("error") or {}) if isinstance(data.get("error"), dict) else {}
            raise LLMError(f"{self.spec.label}: unexpected answer {detail.get('message') or str(data)[:200]}",
                           retryable=True) from e
        finish = str(choice.get("finish_reason") or "")
        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function") or {}
            args, problem = parse_arguments(fn.get("arguments"))
            calls.append(ToolCall(tc.get("id") or new_call_id(), fn.get("name", ""), args, problem))
        content = msg.get("content")
        if isinstance(content, list):           # some servers return a list of parts
            content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
        text = strip_thinking(content)
        if finish == "content_filter" and not text:
            return LLMResponse(provider=self.name, model=self.model, stop="refusal")
        if finish == "length":
            calls = []                           # the last call may be incomplete: never run it
            if not text:
                raise LLMError(f"{self.spec.label}: the answer was cut off", retryable=True)
        if msg.get("refusal") and not text:
            return LLMResponse(str(msg["refusal"]), provider=self.name, model=self.model, stop="refusal")
        raw = {k: msg[k] for k in _ECHO_FIELDS if msg.get(k)}
        return LLMResponse(text, calls, raw=raw or None, provider=self.name, model=self.model,
                           stop="length" if finish == "length" else "")

    def list_models(self) -> list[str]:
        data = self._get(f"{self.spec.base_url.rstrip('/')}/models", self._headers())
        return sorted(m.get("id", "") for m in data.get("data") or [] if isinstance(m, dict) and m.get("id"))
