"""
Tool registry. Every PC action / service is a *tool* with a JSON-schema.
The same definitions are:
  * sent to the active LLM (Claude / GPT / Gemini / Qwen ...) for function calling
  * called directly by the fast offline rules router
So adding a feature = writing one decorated function in tools/.

Flags that keep the user in control:
  confirm    ask before running (always, or decided by a function of the arguments)
  acts       changes something outside the assistant (opens, types, sends, deletes ...)
  untrusted  returns text written by strangers (web pages, e-mails, the screen). After such a
             tool, everything marked "acts" is confirmed first, so that a sentence hidden in an
             e-mail cannot make the assistant do things. That lasts as long as the AI can still
             see the text or a reply based on it, so also in the messages after it.
  desktop    needs the user's own PC; hidden in the web version
"""

from __future__ import annotations

import json
import traceback
from dataclasses import dataclass
from typing import Any, Callable

from config.settings import FALSE_WORDS, TRUE_WORDS
from utils.logger import get_logger

log = get_logger("tools")

DESKTOP_CATEGORIES = {"apps", "system", "keyboard", "screen", "files", "media"}
# Only their length goes into the command log: people dictate passwords and copy private text.
_PRIVATE_ARGS = {"type_text": {"text"}, "clipboard": {"text"}, "read_aloud": {"content"}}
_PRIVATE_RESULTS = {"type_text", "clipboard", "read_email", "read_aloud", "describe_screen"}


@dataclass
class ToolResult:
    text: str
    image: str | None = None      # path to an image to show in the chat (screenshots)
    speak: str | None = None      # override what is spoken (defaults to text)
    data: Any = None
    ok: bool = True
    final: bool = False           # show exactly this; the AI must not rephrase it
    untrusted: bool = False       # this result contains text written by strangers (when only some results of a tool do)


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: Callable
    category: str = "general"
    confirm: bool | Callable[[dict], bool] = False      # ask the user before running?
    summary: Callable[[dict], str] | None = None        # text used in the confirmation question
    needs_llm: bool = False
    acts: bool = False
    untrusted: bool = False
    desktop: bool = False
    # prepare(ctx, args) runs before the question: it fills in what will really happen
    # ("1" becomes the file path) or returns a ToolResult when it cannot work at all.
    prepare: Callable[[Any, dict], "dict | ToolResult"] | None = None

    def needs_confirmation(self, args: dict) -> bool:
        return bool(self.confirm(args)) if callable(self.confirm) else bool(self.confirm)

    def describe_call(self, args: dict) -> str:
        if self.summary:
            try:
                return self.summary(args)
            except Exception:  # noqa: BLE001
                log.exception("Summary of %s failed", self.name)
        pretty = ", ".join(f"{k}: {v}" for k, v in args.items() if not k.startswith("_"))
        return self.name.replace("_", " ") + (f" ({pretty})" if pretty else "")


def P(type_: str, description: str = "", enum: list | None = None, items: dict | None = None) -> dict:
    """Small helper to build a JSON-schema property."""
    prop: dict = {"type": type_}
    if description:
        prop["description"] = description
    enum = [v for v in enum or [] if v not in ("", None)]      # Gemini rejects empty enum values
    if enum:
        prop["enum"] = enum
    if type_ == "array":
        prop["items"] = items or {"type": "string"}
    return prop


def _fit(value: Any, schema: dict) -> Any:
    """Models and rules often send "5" for 5 or "true" for true. Raises ValueError when it can't be fixed."""
    kind = schema.get("type")
    if kind in ("integer", "number") and not isinstance(value, bool):
        number = float(str(value).strip().rstrip("%").replace(",", ""))
        return int(number) if kind == "integer" else number
    if kind == "boolean":
        if isinstance(value, bool):
            return value
        low = str(value).strip().lower()
        if low in TRUE_WORDS or low in FALSE_WORDS:
            return low in TRUE_WORDS
        raise ValueError("true or false expected")
    if kind == "array":
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return list(value)
    if kind == "string":
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        value = str(value)
        allowed = schema.get("enum")
        if allowed and value not in allowed:
            match = next((a for a in allowed if a.lower() == value.strip().lower()), None)
            if match is None:
                raise ValueError(f"one of {', '.join(allowed)} expected")
            return match
    return value


class ToolRegistry:
    def __init__(self):
        self.tools: dict[str, Tool] = {}

    def register(self, t: Tool) -> Tool:
        self.tools[t.name] = t
        return t

    def tool(self, name: str, description: str, params: dict | None = None, required: list | None = None,
             category: str = "general", confirm: bool | Callable = False, summary: Callable | None = None,
             needs_llm: bool = False, acts: bool = False, untrusted: bool = False, desktop: bool | None = None,
             prepare: Callable | None = None):
        def deco(func: Callable):
            schema = {"type": "object", "properties": params or {}, "required": required or []}
            on_pc = category in DESKTOP_CATEGORIES if desktop is None else desktop
            self.register(Tool(name, description, schema, func, category, confirm, summary, needs_llm,
                               acts, untrusted, on_pc, prepare))
            return func
        return deco

    def get(self, name: str) -> Tool | None:
        return self.tools.get(name)

    def desktop_only(self) -> set[str]:
        return {t.name for t in self.tools.values() if t.desktop}

    def schemas(self, exclude: set[str] | None = None) -> list[dict]:
        return [
            {"name": t.name, "description": t.description, "parameters": t.parameters}
            for t in self.tools.values()
            if not exclude or t.name not in exclude
        ]

    def compact_catalog(self, exclude: set[str] | None = None) -> str:
        """One line per tool — used for models without native tool calling."""
        lines = []
        for t in self.tools.values():
            if exclude and t.name in exclude:
                continue
            props = t.parameters.get("properties", {})
            req = set(t.parameters.get("required", []))
            args = ", ".join(f"{k}{'' if k in req else '?'}: {v.get('type', 'string')}" for k, v in props.items())
            lines.append(f"- {t.name}({args}): {t.description}")
        return "\n".join(lines)

    @staticmethod
    def clean_args(t: Tool, args: dict | None) -> dict:
        """
        Drop unknown and empty arguments and fix simple type mistakes, so that small models
        can't break a call. Raises ValueError with a message the model (or user) can act on.
        """
        props = t.parameters.get("properties", {})
        required = t.parameters.get("required", [])
        clean: dict = {}
        for key, value in (args or {}).items():
            if key not in props or value is None or value == "":
                continue
            try:
                clean[key] = _fit(value, props[key])
            except (TypeError, ValueError, OverflowError) as e:
                if key in required:
                    raise ValueError(f"'{value}' doesn't work for {key.replace('_', ' ')}") from e
                log.info("%s: ignoring an unusable value for %s", t.name, key)
        missing = [k.replace("_", " ") for k in required if k not in clean]
        if missing:
            raise ValueError(f"I still need the {' and the '.join(missing)}")
        return clean

    def run(self, name: str, args: dict | None, ctx) -> ToolResult:
        t = self.get(name)
        if not t:
            return ToolResult(f"Unknown tool '{name}'.", ok=False)
        try:
            args = self.clean_args(t, args)
        except ValueError as e:
            return ToolResult(f"I couldn't do that ({name.replace('_', ' ')}): {e}.", ok=False)
        try:
            result = t.func(ctx, **args)
            if not isinstance(result, ToolResult):
                result = ToolResult(str(result) if result is not None else "Done.")
        except Exception as e:  # noqa: BLE001
            log.error("Tool %s failed: %s\n%s", name, e, traceback.format_exc())
            result = ToolResult(f"Sorry, {name.replace('_', ' ')} failed: {e}", ok=False)
        try:
            hidden = _PRIVATE_ARGS.get(name, set())
            logged = {k: f"({len(str(v))} characters)" if k in hidden else v for k, v in args.items()}
            text = f"({len(result.text)} characters)" if name in _PRIVATE_RESULTS and result.ok else result.text
            ctx.memory.log_command(name, logged, text, result.ok)
        except Exception as e:  # noqa: BLE001 - a full disk must not hide the tool's result
            log.warning("Could not write the command log: %s", e)
        return result


registry = ToolRegistry()
tool = registry.tool
