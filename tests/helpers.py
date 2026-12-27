"""
Shared by all test files. Import this first: it keeps the tests away from your real .env and data folder.
Nothing here needs a microphone, speakers, API keys or the internet.
"""

import atexit
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
TEMP = tempfile.mkdtemp(prefix="radheya_test_")
for key in list(os.environ):                        # keys and settings of the developer's own shell
    if key.endswith(("_API_KEY", "_MODEL", "_BASE_URL")) or key.startswith(("RADHEYA_", "EMAIL_")):
        del os.environ[key]
os.environ.update(RADHEYA_DATA_DIR=TEMP, RADHEYA_SKIP_DOTENV="1", QT_QPA_PLATFORM="offscreen", PYGAME_HIDE_SUPPORT_PROMPT="hide",
                  OLLAMA_BASE_URL="http://127.0.0.1:9", LMSTUDIO_BASE_URL="http://127.0.0.1:9/v1")    # nothing listens there


def _clean_up():
    import logging

    logging.shutdown()
    shutil.rmtree(TEMP, ignore_errors=True)


atexit.register(_clean_up)

from core.assistant import Assistant  # noqa: E402
from core.memory import Memory  # noqa: E402
from core.tools import registry  # noqa: E402
from llm import LLMResponse, ToolCall  # noqa: E402


def call(tool, call_id="c1", /, error="", **args):
    """An answer of the AI that asks for one tool."""
    return LLMResponse("", [ToolCall(call_id, tool, args, error)], raw=None, provider="groq", model="test")


def calls(*items):
    """An answer that asks for several tools at once: calls(("open_app", {...}), ...)"""
    return LLMResponse("", [ToolCall(f"c{i}", n, a) for i, (n, a) in enumerate(items)], provider="groq", model="test")


def says(text, stop=""):
    return LLMResponse(text, provider="groq", model="test", stop=stop)


class ScriptedLLM:
    """Stands in for LLMManager.chat and plays back prepared answers."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.requests = []

    def __call__(self, messages, tools=None, tool_catalog="", only=None, prefer=None, cancel=None):
        self.requests.append({"messages": [dict(m) for m in messages], "tools": tools, "prefer": prefer})
        answer = self.answers.pop(0)
        if callable(answer):
            answer = answer(messages)
        if isinstance(answer, Exception):
            raise answer
        return answer


class Recorder:
    """Replaces the real action of some tools, so that tests never touch the PC. Use as a context manager."""

    def __init__(self, *names, result="ok"):
        self.names, self.result, self.calls = names, result, []

    def __enter__(self):
        self._saved = {n: (registry.tools[n].func, registry.tools[n].prepare) for n in self.names}
        for n in self.names:
            registry.tools[n].func = lambda ctx, _n=n, **kw: self.calls.append((_n, kw)) or self.result
        return self

    def __exit__(self, *_):
        for n, (func, prepare) in self._saved.items():
            registry.tools[n].func, registry.tools[n].prepare = func, prepare


def make_assistant(*answers, mode="llm", **kw):
    """An Assistant with an empty in-memory database and a scripted AI. Returns (assistant, script, events)."""
    events = []
    a = Assistant(on_event=lambda kind, data: events.append((kind, data)), enable_audio=False, memory=Memory(":memory:"), **kw)
    a.memory.set_setting("routing_mode", mode)
    script = ScriptedLLM(*answers)
    a.llm.chat = script
    a.llm.has_any = lambda: mode != "rules"
    return a, script, events
