"""The wire format of every kind of AI provider, and what happens when one is slow, broken or missing."""

import json
import os
import threading
import time
import unittest
from unittest import mock

import helpers  # noqa: F401  (must come first)
from helpers import Recorder
from core.assistant import Assistant
from core.memory import Memory
from core.tools import registry
from llm import LLMCancelled, LLMError, LLMManager, LLMResponse
from llm.base import Provider, ToolsUnsupported

KEYS = {k: "test-key" for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GROQ_API_KEY", "DEEPSEEK_API_KEY")}


class ProviderCase(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict(os.environ, KEYS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assistant(self, provider, *responses, order=""):
        """Real provider code; only the network is replaced by canned responses."""
        a = Assistant(enable_audio=False, memory=Memory(":memory:"))
        a.memory.set_setting("provider", provider)
        a.memory.set_setting("fallback_order", order or provider)
        a.memory.set_setting("routing_mode", "llm")
        self.payloads = []
        queue = list(responses)

        def post(p, url, payload, headers=None, timeout=None):
            self.payloads.append(json.loads(json.dumps(payload)))           # must be valid JSON
            answer = queue.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        patcher = mock.patch.object(Provider, "_post", post)
        patcher.start()
        self.addCleanup(patcher.stop)
        return a


class WireFormatTests(ProviderCase):
    def test_openai_compatible_multi_step(self):
        def tool(i, name, args):
            return {"choices": [{"message": {"content": None, "tool_calls": [
                {"id": i, "type": "function", "function": {"name": name, "arguments": args}}]}}]}
        a = self.assistant("groq", tool("c1", "open_app", '{"name": "notepad"}'), tool("c2", "type_text", '{"text": "hello"}'),
                           {"choices": [{"message": {"content": "<think>x</think>Opened Notepad and typed hello."}}]})
        with Recorder("open_app", "type_text") as r:
            self.assertEqual(a.handle("open notepad and type hello"), "Opened Notepad and typed hello.")
        self.assertEqual(r.calls, [("open_app", {"name": "notepad"}), ("type_text", {"text": "hello"})])
        last = self.payloads[-1]["messages"]
        self.assertEqual((last[-1]["role"], last[-1]["tool_call_id"]), ("tool", "c2"))
        self.assertTrue(any(t["function"]["name"] == "set_reminder" for t in self.payloads[0]["tools"]))

    def test_openai_responses_api(self):
        a = self.assistant("openai",
                           {"status": "completed", "output": [
                               {"type": "reasoning", "id": "rs_1", "encrypted_content": "abc", "summary": []},
                               {"type": "function_call", "id": "fc_1", "call_id": "call_1", "name": "open_app", "arguments": '{"name": "notepad"}'}]},
                           {"status": "completed", "output": [
                               {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "Notepad is open."}]}]})
        with Recorder("open_app") as r:
            self.assertEqual(a.handle("open notepad"), "Notepad is open.")
        self.assertEqual(len(r.calls), 1)
        self.assertIs(self.payloads[0]["store"], False)                     # conversations stay out of OpenAI's storage
        kinds = [i.get("type") for i in self.payloads[1]["input"]]
        self.assertIn("reasoning", kinds)
        output = next(i for i in self.payloads[1]["input"] if i.get("type") == "function_call_output")
        self.assertEqual(output["call_id"], "call_1")

    def test_anthropic(self):
        a = self.assistant("anthropic",
                           {"stop_reason": "tool_use", "content": [
                               {"type": "thinking", "thinking": "", "signature": "SIG"}, {"type": "text", "text": "Sure."},
                               {"type": "tool_use", "id": "tu1", "name": "open_app", "input": {"name": "notepad"}}]},
                           {"stop_reason": "end_turn", "content": [{"type": "text", "text": "Notepad is open."}]})
        with Recorder("open_app"):
            self.assertEqual(a.handle("open notepad"), "Notepad is open.")
        second = self.payloads[1]
        self.assertIn("system", second)
        self.assertEqual(second["messages"][-1]["content"][0]["type"], "tool_result")
        self.assertEqual([b["type"] for b in second["messages"][-2]["content"]], ["thinking", "text", "tool_use"])     # unchanged

    def test_gemini_keeps_thought_signature(self):
        part = {"functionCall": {"name": "open_app", "args": {"name": "notepad"}}, "thoughtSignature": "SIG"}
        a = self.assistant("gemini", {"candidates": [{"content": {"role": "model", "parts": [part]}}]},
                           {"candidates": [{"content": {"parts": [{"text": "Done!"}]}}]})
        with Recorder("open_app"):
            self.assertEqual(a.handle("open notepad"), "Done!")
        contents = self.payloads[1]["contents"]
        self.assertEqual(contents[-2]["parts"][0]["thoughtSignature"], "SIG")
        self.assertIn("functionResponse", contents[-1]["parts"][0])

    def test_gemini_schema_rules(self):
        """The original bug: one empty enum value made Gemini refuse every single request."""
        a = self.assistant("gemini", {"candidates": [{"content": {"parts": [{"text": "Hi"}]}}]})
        a.handle("hello")
        declarations = self.payloads[0]["tools"][0]["functionDeclarations"]
        self.assertEqual(len(declarations), len(registry.tools))
        for d in declarations:
            for prop in d.get("parameters", {}).get("properties", {}).values():
                self.assertTrue(all(prop.get("enum", ["x"])), d["name"])
        self.assertNotIn("parameters", next(d for d in declarations if d["name"] == "take_screenshot"))  # empty objects are refused too

    def test_models_without_tool_support(self):
        a = self.assistant("groq", ToolsUnsupported("no tools"),
                           {"choices": [{"message": {"content": '{"tool": "open_app", "arguments": {"name": "notepad"}}'}}]},
                           {"choices": [{"message": {"content": "Opened it."}}]})
        with Recorder("open_app") as r:
            self.assertEqual(a.handle("open notepad"), "Opened it.")
        self.assertEqual(r.calls, [("open_app", {"name": "notepad"})])

    def test_unreadable_arguments(self):
        a = self.assistant("groq", {"choices": [{"message": {"content": "", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "open_app", "arguments": '{"name": '}}]}}]},
            {"choices": [{"message": {"content": "Let me try again."}}]})
        with Recorder("open_app") as r:
            self.assertEqual(a.handle("open notepad"), "Let me try again.")
        self.assertEqual(r.calls, [])


class FallbackTests(ProviderCase):
    def test_next_provider(self):
        a = self.assistant("groq", LLMError("quota exceeded"), {"content": [{"type": "text", "text": "Claude here."}]},
                           order="groq,anthropic")
        self.assertEqual(a.handle("hello"), "Claude here.")

    def manager(self, chat):
        m = LLMManager(Memory(":memory:"))
        m.memory.set_setting("provider", "gemini")
        patcher = mock.patch.object(m, "_chat_one", chat)
        patcher.start()
        self.addCleanup(patcher.stop)
        return m

    def test_backup_model_answers_when_the_main_one_is_slow(self):
        asked = []

        def chat(p, messages, tools, catalog):
            asked.append(p.model)
            if "lite" not in p.model:
                time.sleep(1.5)
            return LLMResponse("from " + p.model, provider=p.name, model=p.model)

        m = self.manager(chat)
        with mock.patch("llm.manager.LLM_BACKUP_AFTER", 0.1):
            t0 = time.time()
            self.assertIn("lite", m.chat([{"role": "user", "content": "hi"}]).text)
            self.assertLess(time.time() - t0, 1)
            m.chat([{"role": "user", "content": "again"}])
        self.assertIn("lite", asked[2])                                     # the slow model is left alone for a while

    def test_backup_model_after_an_error(self):
        def chat(p, messages, tools, catalog):
            if "lite" not in p.model:
                raise LLMError("overloaded", status=503, retryable=True)
            return LLMResponse("ok", provider=p.name, model=p.model)

        self.assertEqual(self.manager(chat).chat([{"role": "user", "content": "hi"}]).text, "ok")

    def test_cancel(self):
        m = self.manager(lambda *a: time.sleep(3))
        cancel = threading.Event()
        threading.Timer(0.2, cancel.set).start()
        t0 = time.time()
        with self.assertRaises(LLMCancelled):
            m.chat([{"role": "user", "content": "hi"}], cancel=cancel)
        self.assertLess(time.time() - t0, 1)

    def test_no_provider_at_all(self):
        with mock.patch.dict(os.environ, {k: "" for k in KEYS}):
            m = LLMManager(Memory(":memory:"))
            self.assertFalse(m.has_any())
            with self.assertRaises(LLMError):
                m.chat([{"role": "user", "content": "hi"}])
            self.assertNotIn("custom", [s["name"] for s in m.status()])     # only listed when it is configured


if __name__ == "__main__":
    unittest.main()
