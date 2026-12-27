"""Google Gemini via the generateContent REST API."""

from __future__ import annotations

import copy

from llm.base import LLMError, LLMResponse, Provider, ToolCall, new_call_id

_ALLOWED_SCHEMA_KEYS = {"type", "description", "properties", "required", "enum", "items", "format", "nullable"}

_DECLINED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "IMAGE_SAFETY"}
# Function calls that another model wrote have no signature. Google documents this value for them.
_NO_SIGNATURE = "skip_thought_signature_validator"


def _clean_schema(schema: dict) -> dict:
    """Gemini accepts an OpenAPI subset; drop unsupported keys and values it rejects."""
    s = {k: copy.deepcopy(v) for k, v in schema.items() if k in _ALLOWED_SCHEMA_KEYS}
    if "properties" in s:
        s["properties"] = {k: _clean_schema(v) for k, v in s["properties"].items()}
    if "items" in s and isinstance(s["items"], dict):
        s["items"] = _clean_schema(s["items"])
    if "enum" in s:
        # One empty string in one enum makes Gemini refuse the *whole* request with
        # "enum[0]: cannot be empty", so a single tool could disable the AI completely.
        s["enum"] = [v for v in s["enum"] or [] if v not in ("", None)]
        if not s["enum"] or s.get("type") != "string":
            s.pop("enum")
    if not s.get("required"):
        s.pop("required", None)
    return s


class GeminiProvider(Provider):
    def _headers(self) -> dict:
        return {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}

    def convert_messages(self, messages: list[dict]) -> tuple[str, list[dict]]:
        system_parts, contents = [], []
        wire_ids: dict[str, str] = {}        # our call id -> the id Gemini gave (if it gave one)

        def push(role: str, parts: list[dict]):
            if contents and contents[-1]["role"] == role:
                contents[-1]["parts"].extend(parts)
            else:
                contents.append({"role": role, "parts": parts})

        for m in messages:
            role = m["role"]
            if role == "system":
                system_parts.append(m["content"])
            elif role == "user":
                parts = [{"text": m.get("content") or "(empty)"}]
                for img in m.get("images") or []:
                    parts.append({"inline_data": {"mime_type": "image/png", "data": img}})
                push("user", parts)
            elif role == "assistant":
                raw = self._own_raw(m)
                if isinstance(raw, list) and raw:
                    push("model", copy.deepcopy(raw))   # unchanged: keeps ids and thought signatures
                    for p in raw:
                        if (p.get("functionCall") or {}).get("id"):
                            wire_ids[p["functionCall"]["id"]] = p["functionCall"]["id"]
                    continue
                parts = []
                if m.get("content"):
                    parts.append({"text": m["content"]})
                for i, tc in enumerate(m.get("tool_calls") or []):
                    part: dict = {"functionCall": {"name": tc.name, "args": tc.args}}
                    if i == 0:
                        part["thoughtSignature"] = _NO_SIGNATURE
                    parts.append(part)
                if parts:
                    push("model", parts)
            elif role == "tool":
                answer = {"name": m.get("name") or "tool",
                          "response": {"result" if m.get("ok", True) else "error": m["content"]}}
                if m["tool_call_id"] in wire_ids:
                    answer["id"] = wire_ids[m["tool_call_id"]]
                push("user", [{"functionResponse": answer}])
        if contents and contents[0]["role"] != "user":
            contents.insert(0, {"role": "user", "parts": [{"text": "(conversation continues)"}]})
        return "\n\n".join(system_parts), contents

    @staticmethod
    def tool_declarations(tools: list[dict]) -> list[dict]:
        decls = []
        for t in tools:
            d = {"name": t["name"], "description": t["description"]}
            params = _clean_schema(t["parameters"])
            if params.get("properties"):          # an empty object schema is rejected
                d["parameters"] = params
            decls.append(d)
        return decls

    def chat(self, messages, tools=None, max_tokens=16000) -> LLMResponse:
        system, contents = self.convert_messages(messages)
        # No output limit is sent: Gemini counts its thinking against it, which can leave an empty answer.
        payload: dict = {"contents": contents}
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        if tools:
            payload["tools"] = [{"functionDeclarations": self.tool_declarations(tools)}]
        url = f"{self.spec.base_url}/models/{self.model}:generateContent"
        data = self._post(url, payload, self._headers())

        cands = data.get("candidates") or []
        if not cands:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            if reason:
                return LLMResponse(provider=self.name, model=self.model, stop="refusal")
            raise LLMError(f"{self.spec.label}: no answer came back", retryable=True)
        finish = str(cands[0].get("finishReason") or "")
        parts = (cands[0].get("content") or {}).get("parts") or []
        text_parts, calls = [], []
        for p in parts:
            if "functionCall" in p:
                fc = p["functionCall"]
                calls.append(ToolCall(fc.get("id") or new_call_id(), fc.get("name", ""), fc.get("args") or {}))
            elif "text" in p and not p.get("thought"):
                text_parts.append(p["text"])
        text = "".join(text_parts).strip()
        if not text and not calls:
            if finish in _DECLINED:
                return LLMResponse(provider=self.name, model=self.model, stop="refusal")
            if finish not in ("STOP", "MAX_TOKENS", ""):     # e.g. MALFORMED_FUNCTION_CALL
                raise LLMError(f"{self.spec.label}: unusable answer ({finish.lower()})", retryable=True)
        return LLMResponse(text, calls, raw=parts, provider=self.name, model=self.model,
                           stop="length" if finish == "MAX_TOKENS" else "")

    def list_models(self) -> list[str]:
        data = self._get(f"{self.spec.base_url}/models?pageSize=200", self._headers())
        return sorted(
            m["name"].split("/", 1)[-1]
            for m in data.get("models", [])
            if "generateContent" in m.get("supportedGenerationMethods", [])
        )
