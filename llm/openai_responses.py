"""
OpenAI (GPT) via the Responses API.

OpenAI's newer models only combine reasoning with function tools on this endpoint;
the older Chat Completions endpoint can answer such a request with an error.
Nothing is stored on OpenAI's side (store = false), so the reasoning items of a
running tool task are kept here and sent back unchanged.
"""

from __future__ import annotations

import copy
import json

from llm.base import LLMError, LLMResponse, Provider, ToolCall, new_call_id
from llm.openai_compat import parse_arguments


class OpenAIResponsesProvider(Provider):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._effort_ok = True       # non-reasoning models reject the setting; learnt from the first answer

    def _headers(self) -> dict:
        return {"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"}

    def convert_messages(self, messages: list[dict]) -> tuple[str, list[dict]]:
        system_parts, items = [], []
        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(m["content"])
            elif role == "user":
                content = [{"type": "input_text", "text": m.get("content") or "(empty)"}]
                for img in m.get("images") or []:
                    content.append({"type": "input_image", "image_url": f"data:image/png;base64,{img}"})
                items.append({"role": "user", "content": content})
            elif role == "assistant":
                raw = self._own_raw(m)
                if isinstance(raw, list) and raw:
                    items.extend(copy.deepcopy(raw))
                    continue
                if m.get("content"):
                    items.append({"role": "assistant", "content": m["content"]})
                for tc in m.get("tool_calls") or []:
                    items.append({"type": "function_call", "call_id": tc.id, "name": tc.name,
                                  "arguments": json.dumps(tc.args, ensure_ascii=False)})
            elif role == "tool":
                items.append({"type": "function_call_output", "call_id": m["tool_call_id"], "output": m["content"]})
        return "\n\n".join(system_parts), items

    def chat(self, messages, tools=None, max_tokens=16000) -> LLMResponse:
        system, items = self.convert_messages(messages)
        payload: dict = {"model": self.model, "input": items, "store": False, "max_output_tokens": max_tokens}
        if system:
            payload["instructions"] = system
        if tools:
            # strict must be switched off explicitly: our tools have optional arguments.
            payload["tools"] = [{"type": "function", "name": t["name"], "description": t["description"],
                                 "parameters": t["parameters"], "strict": False} for t in tools]
        if self._effort_ok:
            payload["reasoning"] = {"effort": "low"}
            payload["include"] = ["reasoning.encrypted_content"]
        url = f"{self.spec.base_url.rstrip('/')}/responses"
        try:
            data = self._post(url, payload, self._headers(), timeout=90)
        except LLMError as e:
            if not (self._effort_ok and e.status == 400 and "reasoning" in str(e).lower()):
                raise
            self._effort_ok = False
            payload.pop("reasoning")
            payload.pop("include")
            data = self._post(url, payload, self._headers(), timeout=90)

        if data.get("status") == "failed":
            detail = (data.get("error") or {}).get("message") or "the request failed"
            raise LLMError(f"{self.spec.label}: {detail}", retryable=True)
        output = data.get("output") or []
        text_parts, refusals, calls = [], [], []
        for item in output:
            if item.get("type") == "message":
                for part in item.get("content") or []:
                    if part.get("type") == "output_text":
                        text_parts.append(part.get("text", ""))
                    elif part.get("type") == "refusal":
                        refusals.append(part.get("refusal", ""))
            elif item.get("type") == "function_call":
                args, problem = parse_arguments(item.get("arguments"))
                calls.append(ToolCall(item.get("call_id") or new_call_id(), item.get("name", ""), args, problem))
        text = "".join(text_parts).strip()
        if refusals and not text and not calls:
            return LLMResponse(" ".join(refusals).strip(), provider=self.name, model=self.model, stop="refusal")
        if data.get("status") == "incomplete":
            reason = (data.get("incomplete_details") or {}).get("reason", "")
            if reason == "content_filter" and not text:
                return LLMResponse(provider=self.name, model=self.model, stop="refusal")
            if not text:
                raise LLMError(f"{self.spec.label}: the answer was cut off", retryable=True)
            return LLMResponse(text, provider=self.name, model=self.model, stop="length")
        return LLMResponse(text, calls, raw=output, provider=self.name, model=self.model)

    def list_models(self) -> list[str]:
        data = self._get(f"{self.spec.base_url.rstrip('/')}/models", self._headers())
        return sorted(m["id"] for m in data.get("data") or [] if m.get("id"))
