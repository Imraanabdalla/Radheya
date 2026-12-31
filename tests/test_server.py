"""The web version, tested through a real server on a free port. Needs requirements-server.txt."""

import io
import json
import os
import re
import socket
import threading
import time
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (must come first)
from helpers import Recorder, call, make_assistant, says

try:
    import fastapi  # noqa: F401
    import uvicorn
except ImportError:
    raise unittest.SkipTest("the web packages are not installed (pip install -r requirements-server.txt)")
import requests

from config.settings import SCREENSHOT_DIR
from llm import LLMCancelled
from server import app as web
from server.auth import COOKIE, Auth, is_loopback, stored_token
from server.events import EventHub

TOKEN = "a-long-enough-test-token"


class ServerCase(unittest.TestCase):
    def serve(self, *answers, token=TOKEN, origins=(), **kw):
        self.a, self.script, _ = make_assistant(*answers, desktop=kw.pop("desktop", False), **kw)
        self.auth, hub = Auth(token, origins), EventHub()
        self.app = web.create_app(self.a, self.auth, hub)
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = web._Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="error", access_log=False,
                                                 server_header=False, timeout_graceful_shutdown=3), hub)
        self.thread = threading.Thread(target=self.server.run, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop)
        end = time.time() + 10
        while not self.server.started and time.time() < end:
            time.sleep(0.01)
        self.url = f"http://127.0.0.1:{self.port}"
        self.http = requests.Session()
        self.http.trust_env = False
        if token:
            self.http.headers["Authorization"] = f"Bearer {token}"

    def stop(self):
        self.server.handle_exit(2, None)
        self.thread.join(10)

    def get(self, path, **kw):
        return self.http.get(self.url + path, timeout=10, **kw)

    def post(self, path, body=None, **kw):
        return self.http.post(self.url + path, json=body, timeout=10, **kw)

    def events(self):
        """Collects events in the background; returns (list, wait-for-type)."""
        got, ready = [], threading.Event()

        def read():
            try:
                with self.http.get(self.url + "/api/events", stream=True, timeout=30) as r:
                    self.assertEqual(r.headers["content-type"].split(";")[0], "text/event-stream")
                    ready.set()
                    for line in r.iter_lines(chunk_size=1, decode_unicode=True):
                        if line.startswith("data: "):
                            got.append(json.loads(line[6:]))
            except requests.RequestException:
                pass

        self.reader = threading.Thread(target=read, daemon=True)
        self.reader.start()
        ready.wait(5)
        time.sleep(0.1)

        def wait(kind, seconds=8):
            end = time.time() + seconds
            while time.time() < end:
                found = [e for e in got if e["type"] == kind]
                if found:
                    return found[-1]
                time.sleep(0.01)
            self.fail(f"no {kind!r} event, only {[e['type'] for e in got]}")
        return got, wait


class SignInTests(ServerCase):
    def test_everything_needs_a_sign_in(self):
        self.serve()
        checked = 0
        for path, methods in self.routes():
            for method in methods - {"HEAD", "OPTIONS"}:
                r = requests.request(method, self.url + re.sub(r"\{\w+\}", "1", path), json={}, timeout=10)
                if path in ("/api/session", "/api/login", "/api/logout", "/healthz", "/"):
                    self.assertLess(r.status_code, 500, path)
                else:
                    self.assertEqual(r.status_code, 401, f"{method} {path}")
                    checked += 1
        self.assertGreater(checked, 18)
        self.assertNotIn(TOKEN, requests.get(self.url + "/").text)
        self.assertEqual(requests.get(self.url + "/api/session").json()["signed_in"], False)

    def routes(self):
        """(path, methods) of all endpoints, also those inside included routers."""
        def walk(routes, prefix=""):
            for r in routes:
                if getattr(r, "methods", None) and hasattr(r, "path"):
                    yield prefix + r.path, set(r.methods)
                elif hasattr(r, "original_router"):
                    yield from walk(r.original_router.routes, prefix)
        return list(walk(self.app.routes))

    def test_cookie(self):
        self.serve()
        s = requests.Session()
        self.assertEqual(s.post(self.url + "/api/login", json={"token": "wrong"}).status_code, 401)
        r = s.post(self.url + "/api/login", json={"token": TOKEN})
        cookie = r.headers["set-cookie"].lower()
        self.assertIn("httponly", cookie)
        self.assertIn("samesite=strict", cookie)
        self.assertNotIn(TOKEN, r.headers["set-cookie"])
        self.assertNotIn("; secure", cookie)                    # plain http on this PC
        self.assertEqual(s.get(self.url + "/api/state").status_code, 200)
        s.post(self.url + "/api/logout")
        self.assertEqual(s.get(self.url + "/api/state").status_code, 401)
        r = requests.post(self.url + "/api/login", json={"token": TOKEN},
                          headers={"Origin": "https://radheya.example", "Host": "radheya.example"})
        self.assertIn("; secure", r.headers["set-cookie"].lower())      # behind an https proxy

    def test_forged_cookies(self):
        self.serve()
        good = self.auth.new_session()
        old = str(int(time.time()) - 5)
        for bad in ("", ".", "x", good[:-1] + ("0" if good[-1] != "0" else "1"), f"{int(time.time()) + 9999}.{good.split('.')[1]}",
                    f"{old}.{self.auth._sign(old).decode()}", "9" * 4000, "²." + "0" * 64):
            self.assertFalse(self.auth.valid_session(bad), bad[:40])
        self.assertTrue(self.auth.valid_session(good))
        self.assertFalse(Auth("another-token").valid_session(good))     # a new token signs everybody out
        self.assertFalse(Auth("").valid_session(good))

    def test_guessing_is_slowed_down(self):
        self.serve()
        s = requests.Session()
        s.post(self.url + "/api/login", json={"token": TOKEN})
        codes = [requests.get(self.url + "/api/state", headers={"Authorization": f"Bearer guess{i}"}).status_code for i in range(12)]
        self.assertEqual(codes, [401] * 10 + [429] * 2)
        self.assertEqual(requests.post(self.url + "/api/login", json={"token": TOKEN}).status_code, 429)
        self.assertEqual(s.get(self.url + "/api/state").status_code, 200)       # who is signed in stays signed in

    def test_generated_token(self):
        folder = Path(helpers.TEMP)
        token, new = stored_token(folder)
        self.assertTrue(new and len(token) >= 30)
        self.assertEqual(stored_token(folder), (token, False))

    def test_only_this_pc_may_go_without_a_token(self):
        self.assertTrue(all(map(is_loopback, ("127.0.0.1", "localhost", "::1", "[::1]"))))
        self.assertFalse(any(map(is_loopback, ("0.0.0.0", "::", "192.168.1.5", "example.com", ""))))
        with mock.patch.object(web.cfg, "SERVER_AUTH_TOKEN", "short"), mock.patch.object(web, "Assistant") as assistant:
            self.assertEqual(web.serve("0.0.0.0", 1), 2)
        assistant.assert_not_called()

    def test_start_as_in_a_container(self):
        """Reachable from outside and no token set. (The port itself is not opened here: that would ask the firewall.)"""
        (Path(helpers.TEMP) / "web_token.txt").unlink(missing_ok=True)
        output, seen = [], []

        async def startup(server, sockets=None):
            seen.append((server.config.host, server.config.port))
            server.started = server.should_exit = True

        for _ in range(2):                                      # first start, restart
            with mock.patch.object(web.cfg, "SERVER_AUTH_TOKEN", ""), mock.patch.object(web.cfg, "DATA_DIR", Path(helpers.TEMP)), \
                    mock.patch.object(uvicorn.Server, "startup", startup), mock.patch.object(uvicorn.Server, "shutdown", mock.AsyncMock()), \
                    mock.patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(web.serve("0.0.0.0", 8080), 0)
                output.append(out.getvalue())
        token = (Path(helpers.TEMP) / "web_token.txt").read_text().strip()
        self.assertIn(f"Sign in with this token: {token}", output[0])
        self.assertNotIn(token, output[1])                      # only once in the log
        self.assertIn("web_token.txt", output[1])
        self.assertEqual(seen, [("0.0.0.0", 8080)] * 2)

    def test_port_in_use(self):
        self.serve()
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out, self.assertRaises(SystemExit) as stopped:
            web.serve("127.0.0.1", self.port)
        self.assertTrue(stopped.exception.code)
        self.assertNotIn("ready", out.getvalue())


class OtherSitesTests(ServerCase):
    def test_changes_from_other_websites(self):
        self.serve(token="", origins=("https://radheya.example",))
        own = f"http://127.0.0.1:{self.port}"
        for headers, code in (({"Origin": "https://evil.example"}, 403), ({"Origin": "null"}, 403), ({"Sec-Fetch-Site": "cross-site"}, 403),
                              ({"Origin": f"http://127.0.0.1:{self.port + 1}"}, 403), ({"Origin": own}, 200),
                              ({"Origin": "https://radheya.example"}, 200), ({}, 200)):
            self.assertEqual(self.post("/api/stop", headers=headers).status_code, code, headers)
        # A form of another website can't send JSON.
        self.assertEqual(self.http.post(self.url + "/api/chat", data='{"text": "hi"}', headers={"Content-Type": "text/plain"}).status_code, 422)

    def test_rebound_names(self):
        self.serve(token="")
        for host, code in (("evil.example", 403), (f"evil.example:{self.port}", 403), (f"localhost:{self.port}", 200), ("[::1]:80", 200)):
            self.assertEqual(self.get("/api/state", headers={"Host": host}).status_code, code, host)

    def test_headers_and_sizes(self):
        self.serve()
        for path in ("/", "/static/app.js", "/api/state", "/nothing", "/api/nothing", "/healthz"):
            r = self.get(path)
            self.assertIn("script-src 'self'", r.headers["content-security-policy"], path)
            self.assertEqual(r.headers["x-content-type-options"], "nosniff")
            self.assertEqual(r.headers["cache-control"], "no-store" if path.startswith("/api") else "no-cache")
            self.assertNotIn("server", r.headers)
        for path in ("/docs", "/openapi.json", "/static/../app.py", "/static/%2e%2e/app.py"):
            self.assertEqual(self.get(path).status_code, 404, path)
        self.assertEqual(self.post("/api/chat", {"text": "x" * 300_000}).status_code, 413)
        chunks = (b'{"text": "' + b"x" * 100_000 for _ in range(5))
        self.assertEqual(self.http.post(self.url + "/api/chat", data=chunks, headers={"Content-Type": "application/json"}).status_code, 413)
        self.assertEqual(self.post("/api/chat", {"text": "x" * 30_000}).status_code, 422)


class PageTests(ServerCase):
    def test_files(self):
        self.serve()
        page = self.get("/").text
        self.assertNotRegex(page, r"<script(?![^>]*src=)|\sstyle=|\son\w+=")           # the policy would block those
        for path in re.findall(r'(?:src|href)="(/static/[^"]+)"', page):
            r = self.get(path)
            self.assertEqual(r.status_code, 200, path)
        self.assertIn("javascript", self.get("/static/app.js").headers["content-type"])
        icons = self.get("/static/manifest.webmanifest").json()["icons"]
        self.assertTrue(all(self.get(i["src"]).status_code == 200 for i in icons))
        self.assertNotIn("innerHTML", self.get("/static/app.js").text)

    def test_health(self):
        self.serve()
        self.assertEqual(requests.get(self.url + "/healthz").json()["status"], "ok")
        self.a.scheduler.stop()
        self.a.scheduler._thread.join(3)
        self.assertEqual(requests.get(self.url + "/healthz").status_code, 503)


class ConversationTests(ServerCase):
    def test_question_and_answer(self):
        self.serve(says("**Hello!** See https://example.com"))
        got, wait = self.events()
        self.assertEqual(self.post("/api/chat", {"text": "hi"}).status_code, 202)
        reply = wait("assistant")
        self.assertEqual(reply["text"], "**Hello!** See https://example.com")
        self.assertEqual(reply["speak"], "Hello! See link on screen")
        self.assertEqual([e["type"] for e in got if e["type"] in ("user", "thinking", "assistant")], ["user", "thinking", "thinking", "assistant"])
        state = self.get("/api/state").json()
        self.assertEqual([m["content"] for m in state["messages"]], ["hi", reply["text"]])
        self.assertEqual(state["messages"][-1]["id"], reply["id"])          # so that the page can tell they are the same
        self.assertEqual(state["conversation"]["title"], "hi")

    def test_script_mode_and_confirmation(self):
        self.serve(call("send_email", to="Ritesh", subject="Hi", body="See you"), says("Sent."))
        self.a.memory.upsert_contact("Ritesh", "r@example.com")
        self.a.email.configured = lambda: True
        with mock.patch.object(self.a.email, "send", return_value="E-mail sent.") as send:
            r = self.post("/api/chat", {"text": "email ritesh", "wait": True}).json()
            self.assertTrue(r["needs_confirmation"])
            self.assertIn("r@example.com", r["reply"])
            self.assertIn("Should I send", self.get("/api/state").json()["question"])
            send.assert_not_called()
            self.assertEqual(self.post("/api/chat", {"text": "yes", "wait": True}).json(), {"reply": "Sent.", "needs_confirmation": False})
            send.assert_called_once()

    def test_stop_and_queue(self):
        self.serve()
        started = threading.Event()

        def slow(messages, tools=None, cancel=None, **_):
            started.set()
            if cancel.wait(8):
                raise LLMCancelled("stopped")

        self.a.llm.chat = slow
        _, wait = self.events()
        self.post("/api/chat", {"text": "think"})
        started.wait(5)
        codes = [self.post("/api/chat", {"text": f"more {i}"}).status_code for i in range(6)]
        self.assertEqual(codes, [202] * 4 + [429] * 2)
        self.assertEqual(self.post("/api/chat", {"text": "stop"}).json(), {"reply_expected": False})      # needs no place in the queue
        self.assertEqual(wait("assistant", 3)["text"], "Stopped.")
        for _ in range(8):                                  # the others are stopped one after another
            self.post("/api/stop")
            time.sleep(0.05)

    def test_reminder_reaches_the_browser(self):
        self.serve(mode="rules")
        _, wait = self.events()
        self.a.memory.add_reminder("Call mom", datetime.now() + timedelta(seconds=1))
        event = wait("reminder")
        self.assertEqual((event["reminder"]["text"], event["missed"]), ("Call mom", False))
        self.assertEqual(self.get("/api/state").json()["messages"][-1]["id"], event["id"])

    def test_history(self):
        self.serve(says("One"), says("Two"))
        _, wait = self.events()
        self.post("/api/chat", {"text": "first", "wait": True})
        self.post("/api/conversations")
        wait("conversation_reset")
        self.post("/api/chat", {"text": "second", "wait": True})
        old = [c for c in self.get("/api/conversations").json() if c["title"] == "first"][0]["id"]
        self.assertEqual([m["content"] for m in self.get(f"/api/conversations/{old}").json()], ["first", "One"])
        self.assertEqual(len(self.get("/api/search", params={"q": "tw%"}).json()), 0)
        self.assertEqual(self.get("/api/search", params={"q": "two"}).json()[0]["content"], "Two")
        self.post(f"/api/conversations/{old}/open")
        self.assertEqual(self.get("/api/state").json()["conversation"]["title"], "first")
        self.assertEqual(self.post("/api/conversations/999/open").status_code, 404)
        self.http.delete(self.url + f"/api/conversations/{old}")
        self.assertEqual(self.get("/api/state").json()["messages"], [])

    def test_late_answer_stays_in_its_conversation(self):
        self.serve()
        started, release = threading.Event(), threading.Event()

        def slow(messages, tools=None, cancel=None, **_):
            started.set()
            release.wait(5)
            return says("Late answer")

        self.a.llm.chat = slow
        _, wait = self.events()
        first = self.get("/api/state").json()["conversation"]["id"]
        self.post("/api/chat", {"text": "slow question"})
        self.assertTrue(started.wait(5))
        second = self.post("/api/conversations").json()["id"]
        release.set()
        answer = wait("assistant")
        self.assertEqual(answer["conversation_id"], first)          # the page doesn't show it in the new chat
        self.assertEqual(self.get("/api/state").json()["messages"], [])
        self.assertEqual([m["content"] for m in self.get(f"/api/conversations/{first}").json()], ["slow question", "Late answer"])
        self.assertNotEqual(first, second)

    def test_question_from_another_conversation_is_not_shown(self):
        self.serve(call("send_email", to="Ritesh", subject="Hi", body="See you"))
        self.a.memory.upsert_contact("Ritesh", "r@example.com")
        self.a.email.configured = lambda: True
        self.post("/api/chat", {"text": "email ritesh", "wait": True})
        self.assertIn("Should I send", self.get("/api/state").json()["question"])
        first = self.a.memory.conversation_id
        self.a.memory.new_conversation()                            # another window opened a new chat
        self.assertIsNone(self.get("/api/state").json()["question"])
        self.a.memory.switch_conversation(first)
        self.assertIn("Should I send", self.get("/api/state").json()["question"])

    def test_shutdown_with_open_windows(self):
        self.serve()
        self.events()
        t0 = time.time()
        self.stop()
        self.assertFalse(self.thread.is_alive())
        self.assertLess(time.time() - t0, 3)
        self.reader.join(3)
        self.assertFalse(self.reader.is_alive())


class DataTests(ServerCase):
    def test_failed_reminder_is_visible_and_can_be_dismissed(self):
        self.serve()
        rid = self.a.memory.add_reminder("test", datetime.now() + timedelta(hours=2))
        self.a.memory.update_reminder(rid, status="failed")
        row, = self.get("/api/data/reminders").json()
        self.assertEqual(row["status"], "failed")
        self.assertEqual(self.http.delete(self.url + f"/api/data/reminders/{rid}").json(), [])

    def test_lists(self):
        self.serve()
        row = self.post("/api/data/todos", {"text": "Buy milk"}).json()[0]
        done = self.http.patch(self.url + f"/api/data/todos/{row['id']}", json={"done": True}).json()[0]
        self.assertEqual((done["task"], done["done"]), ("Buy milk", 1))
        self.assertEqual(self.http.delete(self.url + f"/api/data/todos/{row['id']}").json(), [])
        self.assertEqual(len(self.post("/api/data/notes", {"text": "n"}).json()), 1)
        self.assertEqual(len(self.post("/api/data/memories", {"text": "Likes tea"}).json()), 1)
        self.assertEqual(self.post("/api/data/contacts", {"name": "P", "email": "nonsense"}).status_code, 400)
        self.assertEqual(self.post("/api/data/contacts", {"name": "P", "email": "p@example.com"}).json()[0]["email"], "p@example.com")
        self.a.memory.add_reminder("Pay", datetime.now() + timedelta(hours=30), "daily")
        self.assertEqual(self.get("/api/data/reminders").json()[0]["repeats"], "every day")
        for method, path in (("GET", "/api/data/settings"), ("POST", "/api/data/reminders"), ("DELETE", "/api/data/email_log/1")):
            self.assertEqual(self.http.request(method, self.url + path, json={"text": "x"}).status_code, 404, path)
        self.assertEqual(self.post("/api/data/notes", {"text": "  "}).status_code, 400)

    def test_settings(self):
        self.serve()
        _, wait = self.events()
        keys = {s["key"]: s for s in self.get("/api/settings").json()}
        self.assertEqual(keys["theme"]["choices"], ["dark", "light"])
        r = self.http.patch(self.url + "/api/settings", json={"theme": "light", "tts_rate": 9999, "music_dir": "/", "default_city": "Pune"}).json()
        self.assertEqual(sorted(r["saved"]), ["default_city", "theme"])
        self.assertEqual(set(r["problems"]), {"tts_rate", "music_dir"})
        self.assertEqual(self.a.setting("theme"), "light")
        wait("settings_changed")
        self.assertEqual(self.post("/api/providers", {"name": "nonsense"}).status_code, 400)
        self.assertEqual(self.post("/api/providers", {"name": "groq", "model": "x/y"}).json()["chosen"], "groq")
        self.assertEqual(self.a.llm.model_for("groq"), "x/y")
        self.assertEqual(self.post("/api/timezone", {"name": "../../etc/passwd"}).status_code, 422)

    def set_tz(self, name):
        """Changes TZ for one test (None removes it). The old value comes back afterwards."""
        self.addCleanup(time.tzset)                                         # runs last, when TZ is back
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("TZ", None)
        if name:
            os.environ["TZ"] = name
        time.tzset()

    @unittest.skipUnless(hasattr(time, "tzset"), "Windows takes the time zone from the system")
    def test_time_zone_of_the_user(self):
        self.set_tz(None)
        self.serve()
        for name, offset in (("Asia/Calcutta", 330), ("America/New_York", None), ("Asia/Kolkata", 330)):
            self.assertTrue(self.post("/api/timezone", {"name": name}).json()["used"], name)
            if offset:
                self.assertEqual(datetime.now().astimezone().utcoffset(), timedelta(minutes=offset), name)
        self.assertFalse(self.post("/api/timezone", {"name": "Mars/Olympus"}).json()["used"])
        self.assertEqual(self.a.memory.get_setting("time_zone", ""), "Asia/Kolkata")

    @unittest.skipUnless(hasattr(time, "tzset"), "Windows takes the time zone from the system")
    def test_a_chosen_tz_is_kept(self):
        self.set_tz("Asia/Kolkata")
        self.serve()
        self.assertFalse(self.post("/api/timezone", {"name": "America/New_York"}).json()["used"])
        self.assertEqual(os.environ["TZ"], "Asia/Kolkata")
        self.assertEqual(self.a.memory.get_setting("time_zone", ""), "")


class PcControlTests(ServerCase):
    def test_screenshots(self):
        SCREENSHOT_DIR.mkdir(parents=True, exist_ok=True)
        (SCREENSHOT_DIR / "screenshot_1.png").write_bytes(b"png")
        (SCREENSHOT_DIR.parent / "secret.png").write_bytes(b"secret")
        self.serve()                                                        # the normal web version has none
        self.assertEqual(self.get("/api/screenshots/screenshot_1.png").status_code, 404)
        self.stop()
        from core.tools import ToolResult
        self.serve(call("take_screenshot"), says("Here it is."), desktop=True)
        _, wait = self.events()
        with Recorder("take_screenshot", result=ToolResult("Saved", image=str(SCREENSHOT_DIR / "screenshot_1.png"))):
            self.post("/api/chat", {"text": "screenshot"})
            self.assertEqual(wait("assistant")["image"], "/api/screenshots/screenshot_1.png")
        self.assertEqual(self.get("/api/screenshots/screenshot_1.png").content, b"png")
        for name in ("..%2Fsecret.png", "%2e%2e/secret.png", "..%5Csecret.png", "screenshot_1.png%00", "nope.png"):
            self.assertEqual(self.get(f"/api/screenshots/{name}").status_code, 404, name)
        self.assertEqual(requests.get(self.url + "/api/screenshots/screenshot_1.png").status_code, 401)


if __name__ == "__main__":
    unittest.main()
