"""Tools that control the assistant itself: models, settings, conversations, voice."""

from __future__ import annotations

from config.settings import PROVIDERS, USER_EDITABLE_SETTINGS, coerce_setting
from core.tools import P, ToolResult, tool
from llm import LLMError, resolve_provider_name


@tool("switch_model", "Switch the AI brain: Claude, GPT/OpenAI, Gemini, Ollama (local Qwen/Llama/Kimi), Kimi, Qwen, "
      "DeepSeek, Groq, OpenRouter, or 'auto'. Optionally a specific model id.",
      {"provider": P("string", "Provider name or alias"), "model": P("string", "Optional model id")},
      ["provider"], category="assistant")
def switch_model(ctx, provider: str, model: str = ""):
    name = "auto" if provider.strip().lower() in ("auto", "automatic", "default") else resolve_provider_name(provider)
    if not name:
        return f"I don't know a provider called '{provider}'. Options: " + ", ".join(PROVIDERS)
    ctx.llm.set_active(name, model or None)
    ctx.emit("settings_changed")
    if name == "auto":
        return f"Automatic model selection on. Using {ctx.llm.describe_active()}."
    note = "" if ctx.llm.is_available(name) else (
        " ⚠ It isn't reachable yet — start Ollama/LM Studio." if PROVIDERS[name].local
        else f" ⚠ Add {PROVIDERS[name].key_env} to .env first.")
    return f"Switched to {PROVIDERS[name].label} ({ctx.llm.model_for(name)}).{note}"


@tool("list_models", "List the models available from a provider (or the status of all providers).",
      {"provider": P("string", "Provider name; empty = overview")}, category="assistant")
def list_models(ctx, provider: str = ""):
    if not provider:
        lines = []
        for s in ctx.llm.status():
            mark = "✅" if s["available"] else ("🔑 missing key" if s["has_key"] is False else "⏸ not running")
            lines.append(f"- {s['label']}: {s['model']} {mark}")
        return f"Active: {ctx.llm.describe_active()}\n" + "\n".join(lines)
    name = resolve_provider_name(provider)
    if not name:
        return f"Unknown provider {provider}."
    try:
        models = ctx.llm.list_models(name)
    except LLMError as e:
        return str(e)
    return f"{PROVIDERS[name].label} models ({len(models)}):\n" + "\n".join(f"- {m}" for m in models[:40])


@tool("ask_model", "Ask one specific AI model a question without switching (e.g. 'ask Gemini …').",
      {"provider": P("string", "Provider name or alias"), "question": P("string", "The question")},
      ["provider", "question"], category="assistant", needs_llm=True)
def ask_model(ctx, provider: str, question: str):
    name = resolve_provider_name(provider)
    if not name or not ctx.llm.is_available(name):
        return ToolResult(f"{provider} isn't set up.", ok=False)
    try:
        r = ctx.llm.ask(question, system=ctx.short_system_prompt(), provider=name, cancel=ctx.cancel)
    except LLMError as e:
        return ToolResult(str(e), ok=False)
    return ToolResult(f"**{PROVIDERS[name].label}** ({r.model}) says:\n{r.text}", speak=r.text, final=True)


@tool("compare_models", "Ask ALL configured AI models the same question in parallel and show their answers side by side.",
      {"question": P("string", "The question")}, ["question"], category="assistant", needs_llm=True)
def compare_models(ctx, question: str):
    results = ctx.llm.compare(question, system=ctx.short_system_prompt(), cancel=ctx.cancel)
    if not results:
        return "No AI models are configured to compare."
    parts = [f"### {r['label']} · {r['model']} ({r['seconds']}s){'' if r['ok'] else ' ❌'}\n{r['text']}" for r in results]
    ok = [r for r in results if r["ok"]]
    fastest = min(ok, key=lambda r: r["seconds"]) if ok else None
    speak = f"I asked {len(results)} models. " + (f"{fastest['label']} was fastest. " if fastest else "") + \
        "Their answers are on screen."
    return ToolResult("\n\n".join(parts), speak=speak, final=True)


@tool("change_setting", "Change an assistant setting. Keys: " + ", ".join(USER_EDITABLE_SETTINGS),
      {"key": P("string", "Setting key", enum=list(USER_EDITABLE_SETTINGS)), "value": P("string", "New value")},
      ["key"], category="assistant", acts=True,
      summary=lambda a: f"change the setting '{a.get('key', '').replace('_', ' ')}' to '{a.get('value', '')}'")
def change_setting(ctx, key: str, value: str = ""):
    try:
        val = coerce_setting(key, value)
    except ValueError as e:
        return ToolResult(f"I couldn't change {key.replace('_', ' ')}: {e}.", ok=False)
    if key == "provider":
        return switch_model(ctx, str(val))
    ctx.memory.set_setting(key, val)
    ctx.emit("settings_changed")
    shown = {True: "on", False: "off", "": "empty"}.get(val, val) if isinstance(val, (bool, str)) else val
    return f"Done. {key.replace('_', ' ').capitalize()} is now {shown}."


@tool("adjust_speech", "Make the voice faster/slower/louder/quieter, switch male/female voice, or mute/unmute spoken replies.",
      {"action": P("string", "faster, slower, louder, quieter, male, female, mute, unmute",
                   enum=["faster", "slower", "louder", "quieter", "male", "female", "mute", "unmute"])},
      ["action"], category="assistant")
def adjust_speech(ctx, action: str):
    m = ctx.memory
    if action in ("faster", "slower"):
        rate = int(m.get_setting("tts_rate")) + (25 if action == "faster" else -25)
        m.set_setting("tts_rate", max(80, min(320, rate)))
        msg = f"Okay, speaking {action} now."
    elif action in ("louder", "quieter"):
        vol = float(m.get_setting("tts_volume")) + (0.2 if action == "louder" else -0.2)
        m.set_setting("tts_volume", round(max(0.1, min(1.0, vol)), 2))
        msg = f"Voice volume is now {int(float(m.get_setting('tts_volume')) * 100)}%."
    elif action in ("male", "female"):
        m.set_setting("tts_voice", action)
        if str(m.get_setting("tts_engine")) == "edge":
            m.set_setting("edge_voice", "en-IN-PrabhatNeural" if action == "male" else "en-IN-NeerjaNeural")
        msg = f"Switched to a {action} voice."
    elif action == "mute":
        m.set_setting("voice_enabled", False)
        msg = "Voice replies off. I'll only show text."
    else:
        m.set_setting("voice_enabled", True)
        msg = "Voice replies on."
    ctx.emit("settings_changed")
    return msg


@tool("show_settings", "Show current settings.", category="assistant")
def show_settings(ctx):
    s = ctx.memory.all_settings()
    return "Current settings:\n" + "\n".join(f"- {k}: {s.get(k)}" for k in USER_EDITABLE_SETTINGS)


@tool("new_conversation", "Start a fresh conversation (old ones stay in History).", category="assistant")
def new_conversation(ctx):
    ctx.new_conversation()
    return "Started a new conversation."


@tool("read_aloud", "Read text aloud: the clipboard, a file, or given text. The user can say 'stop' anytime.",
      {"source": P("string", "clipboard, file, or text", enum=["clipboard", "file", "text"]),
       "content": P("string", "File path, or the text to read")}, ["source"], category="assistant")
def read_aloud(ctx, source: str, content: str = ""):
    from pathlib import Path

    from services.system import clipboard_get

    if source != "text" and not ctx.desktop:
        return "I can only read files and the clipboard aloud in the desktop app."
    if not ctx.setting("voice_enabled"):
        return "My voice is switched off. Say 'unmute voice' first."
    if source == "clipboard":
        text = clipboard_get()
    elif source == "file":
        p = Path(content).expanduser()
        if not p.is_file():
            return f"I can't find the file {content}."
        if p.suffix.lower() == ".pdf":
            try:
                from pypdf import PdfReader

                text = "\n".join((pg.extract_text() or "") for pg in PdfReader(str(p)).pages[:20])
            except Exception as e:  # noqa: BLE001 - protected or damaged file
                return f"I couldn't read that PDF: {e}"
        elif p.suffix.lower() in (".docx", ".xlsx", ".pptx", ".doc", ".xls", ".ppt", ".zip", ".exe", ".jpg", ".png", ".mp3", ".mp4"):
            return f"I can read text and PDF files aloud, but not {p.suffix} files."
        else:
            text = p.read_text(encoding="utf-8", errors="ignore")
    else:
        text = content
    text = (text or "").strip()
    if not text:
        return "There's nothing to read."
    return ToolResult(f"Reading aloud ({len(text)} characters). Say 'stop' to stop.", speak=text, data={"full_read": True}, final=True)


@tool("assistant_help", "Explain what the assistant can do.", category="assistant")
def assistant_help(ctx):
    return ctx.capabilities_text()


@tool("usage_stats", "Show how often the assistant has been used.", category="assistant")
def usage_stats(ctx):
    st = ctx.memory.usage_stats()
    top = ", ".join(f"{t['tool']} ({t['n']})" for t in st["top_commands"]) or "none yet"
    return (f"{st['conversations']} conversations, {st['messages']} messages, {st['commands']} actions run. "
            f"Most used: {top}.")
