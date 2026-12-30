"""Tools and services: definitions, web pages, e-mail, files, speech, music. No real mail, audio or clicks."""

import http.server
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import helpers  # noqa: F401  (must come first)
from core.memory import Memory
from core.tools import P, ToolResult, registry
from services import email_service, files, info, web
from services.media import MusicPlayer
from services.speech_output import Speaker, split_sentences
from services.voice_input import Listener


class ToolDefinitionTests(unittest.TestCase):
    def test_every_schema_is_valid(self):
        for t in registry.tools.values():
            props = t.parameters["properties"]
            self.assertLessEqual(set(t.parameters["required"]), set(props), t.name)
            self.assertRegex(t.name, r"^[a-z_]{1,64}$")
            for key, prop in props.items():
                self.assertIn(prop["type"], ("string", "integer", "number", "boolean", "array"), f"{t.name}.{key}")
                self.assertTrue(all(prop.get("enum", ["x"])), f"{t.name}.{key}: empty enum value")
            code = t.func.__code__
            self.assertEqual(set(code.co_varnames[1:code.co_argcount]), set(props), f"{t.name}: function and schema differ")

    def test_questions_are_readable(self):
        sample = {"string": "x", "integer": 5, "number": 1.5, "boolean": True, "array": ["a"]}
        for t in registry.tools.values():
            if t.acts or t.confirm:
                self.assertTrue(t.summary, t.name)
                text = t.describe_call({k: (v.get("enum") or [sample[v["type"]]])[0] for k, v in t.parameters["properties"].items()})
                self.assertNotIn("None", text, t.name)

    def test_arguments_are_repaired(self):
        volume = registry.get("volume")
        self.assertEqual(registry.clean_args(volume, {"action": "SET", "value": "40%", "extra": 1}), {"action": "set", "value": 40})
        for bad in ({}, {"action": "explode"}):
            with self.assertRaises(ValueError):
                registry.clean_args(volume, bad)
        self.assertNotIn("", P("string", enum=["", "a"])["enum"])

    def test_private_text_stays_out_of_the_log(self):
        m = Memory(":memory:")
        with helpers.Recorder("type_text", "clipboard", "read_email", result="hunter2"):
            for name, args in (("type_text", {"text": "hunter2"}), ("clipboard", {"action": "set", "text": "hunter2"}),
                               ("clipboard", {"action": "get"}), ("read_email", {"number": 1})):
                registry.run(name, args, mock.Mock(memory=m))
        rows = m.query("SELECT * FROM command_log")
        self.assertEqual(len(rows), 4)
        for row in rows:
            self.assertNotIn("hunter2", f"{row['args']} {row['result']}", row["tool"])

    def test_a_crashing_tool_is_reported(self):
        with mock.patch.object(registry.get("os_info"), "func", side_effect=RuntimeError("boom")), self.assertLogs("assistant.tools", "ERROR"):
            result = registry.run("os_info", {}, mock.Mock())
        self.assertIsInstance(result, ToolResult)
        self.assertFalse(result.ok)


class WikipediaTests(unittest.TestCase):
    def test_title_is_encoded_as_one_path_segment(self):
        search = mock.Mock()
        search.json.return_value = ["AC/DC", ["AC/DC"], [], []]
        summary = mock.Mock()
        summary.json.return_value = {"extract": "AC/DC is a band. It formed in Australia."}
        with mock.patch.object(info.requests, "get", side_effect=[search, summary]) as get:
            result = info.wikipedia("AC/DC", sentences=1)
        self.assertEqual(get.call_args.args[0], "https://en.wikipedia.org/api/rest_v1/page/summary/AC%2FDC")
        self.assertEqual(result, "AC/DC: AC/DC is a band.")

    def test_empty_extract_has_clear_message(self):
        for data in ({}, {"extract": ""}, {"extract": None}, {"extract": "  "}):
            with self.subTest(data=data):
                search = mock.Mock()
                search.json.return_value = ["AC/DC", ["AC/DC"], [], []]
                summary = mock.Mock()
                summary.json.return_value = data
                with mock.patch.object(info.requests, "get", side_effect=[search, summary]):
                    self.assertEqual(info.wikipedia("AC/DC"), "Wikipedia has no summary for AC/DC.")


class _Site(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.hits += 1
        if self.server.target:
            self.send_response(302)
            self.send_header("Location", self.server.target)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", self.server.kind)
        self.end_headers()
        self.wfile.write(self.server.body)

    def log_message(self, *_):
        pass


class WebPageTests(unittest.TestCase):
    def site(self, body=b"<html><title>T</title><script>x()</script><p>secret</p></html>", kind="text/html", target=""):
        s = http.server.HTTPServer(("127.0.0.1", 0), _Site)
        s.hits, s.body, s.kind, s.target, s.url = 0, body, kind, target, f"http://127.0.0.1:{s.server_port}/"
        threading.Thread(target=s.serve_forever, args=(0.05,), daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return s

    def test_private_addresses(self):
        s = self.site()
        for url in (s.url, s.url.replace("127.0.0.1", "localhost"), s.url.replace("127.0.0.1", "[::ffff:127.0.0.1]"),
                    "http://169.254.169.254/latest/meta-data/", "http://192.168.1.1/", "http://10.0.0.1/", "http://[::1]/",
                    "file:///c:/windows/win.ini", "ftp://example.com/x"):
            with self.assertRaises(web.PageError, msg=url):
                web.read_page(url)
        self.assertEqual(s.hits, 0)                                         # not even a request was sent

    def test_redirect_to_a_private_address(self):
        """A public page may not lead the assistant into the local network."""
        inside = self.site()
        outside = self.site(target=inside.url)
        real = web._is_public
        # The first server plays "the internet": its connection is allowed, every other one gets the normal check.
        first = []

        def only_first(sock):
            if not first and sock.getpeername()[1] == outside.server_port:
                first.append(1)
                return sock
            return web_only_public(sock)

        web_only_public = web._only_public
        with mock.patch.object(web, "_only_public", only_first), mock.patch.object(web, "_is_public", lambda ip: real(ip)):
            with self.assertRaises(web.PageError):
                web.read_page(outside.url.replace("127.0.0.1", "localhost"))
        self.assertEqual((outside.hits, inside.hits), (1, 0))

    def test_reading(self):
        with mock.patch.object(web.cfg, "ALLOW_PRIVATE_URLS", True):
            self.assertEqual(web.read_page(self.site().url)[:2], ("T", "secret"))
            hindi = "<meta charset=utf-8><p>नमस्ते &amp; welcome<nav>menu".encode()
            self.assertEqual(web.read_page(self.site(hindi).url)[1], "नमस्ते & welcome")
            with self.assertRaises(web.PageError):
                web.read_page(self.site(b"\x89PNG", "image/png").url)
            with mock.patch.object(web, "MAX_BYTES", 100_000):              # an endless page is cut off
                self.assertLess(len(web.read_page(self.site(b"a" * 3_000_000, "text/plain").url)[1]), 400_000)


class WeatherUnitsTests(unittest.TestCase):
    def _get(self, routes):
        """A stand-in for requests.get: routes maps a URL part to a JSON answer."""
        calls = []

        def fake(url, params=None, **kw):
            calls.append(url)
            for part, data in routes.items():
                if part in url:
                    if isinstance(data, Exception):
                        raise data
                    response = mock.Mock(ok=True)
                    response.json.return_value = data
                    response.raise_for_status.return_value = None
                    return response
            raise AssertionError(f"unexpected URL {url}")

        return fake, calls

    OW = {"name": "Pune", "weather": [{"description": "clear sky"}],
          "main": {"temp": 25.0, "feels_like": 25.0, "humidity": 40}, "wind": {"speed": 2.0}}
    WTTR = {"nearest_area": [{"areaName": [{"value": "Pune"}]}],
            "current_condition": [{"weatherDesc": [{"value": "Sunny"}], "temp_C": "25", "FeelsLikeC": "25",
                                   "humidity": "40", "windspeedKmph": "16"}],
            "weather": [{"date": "2026-12-31", "mintempC": "15", "maxtempC": "30", "hourly": [
                {"weatherDesc": [{"value": "Clear"}], "chanceofrain": "10"}] * 5}]}
    GEO = {"results": [{"name": "Pune", "latitude": 18.52, "longitude": 73.86}]}
    METEO = {"current": {"temperature_2m": 25.0, "apparent_temperature": 25.0, "relative_humidity_2m": 40,
                        "weather_code": 0, "wind_speed_10m": 16.0},
             "daily": {"time": ["2026-12-31", "2027-01-01", "2027-01-02"], "weather_code": [0, 61, 3],
                       "temperature_2m_max": [30.0, 28.0, 27.0], "temperature_2m_min": [15.0, 16.0, 14.0],
                       "precipitation_probability_max": [10, 80, 20]}}

    def test_openweather_metric_is_unchanged(self):
        fake, _ = self._get({"openweathermap": self.OW})
        with mock.patch.object(info.cfg, "OPENWEATHER_API_KEY", "key"), mock.patch.object(info.requests, "get", fake):
            self.assertEqual(info.weather("Pune"),
                             "In Pune it's clear sky, 25°C (feels like 25°C), humidity 40%, wind 7 km/h.")

    def test_openweather_imperial(self):
        fake, _ = self._get({"openweathermap": self.OW})
        with mock.patch.object(info.cfg, "OPENWEATHER_API_KEY", "key"), mock.patch.object(info.requests, "get", fake):
            self.assertEqual(info.weather("Pune", 0, "imperial"),
                             "In Pune it's clear sky, 77°F (feels like 77°F), humidity 40%, wind 4 mph.")

    def test_wttr_current_and_forecast(self):
        fake, _ = self._get({"wttr.in": self.WTTR})
        with mock.patch.object(info.requests, "get", fake):
            self.assertEqual(info._wttr("Pune", 0),
                             "In Pune it's sunny, 25°C (feels like 25°C), humidity 40%, wind 16 km/h.")
            self.assertEqual(info._wttr("Pune", 1, "metric"),
                             "Forecast for Pune:\n- Thursday: Clear, 15–30°C, 10% chance of rain")
            self.assertEqual(info._wttr("Pune", 0, "imperial"),
                             "In Pune it's sunny, 77°F (feels like 77°F), humidity 40%, wind 10 mph.")
            self.assertEqual(info._wttr("Pune", 1, "imperial"),
                             "Forecast for Pune:\n- Thursday: Clear, 59–86°F, 10% chance of rain")

    def test_open_meteo_current_and_forecast(self):
        fake, _ = self._get({"geocoding-api": self.GEO, "api.open-meteo": self.METEO})
        with mock.patch.object(info.requests, "get", fake):
            self.assertEqual(info._open_meteo("Pune", 0),
                             "In Pune it's clear sky, 25°C (feels like 25°C), humidity 40%, wind 16 km/h.")
            self.assertEqual(info._open_meteo("Pune", 1, "imperial"),
                             "Forecast for Pune:\n- Thursday: clear sky, 59–86°F, 10% chance of rain")
            self.assertIn("77°F (feels like 77°F)", info._open_meteo("Pune", 0, "imperial"))
            self.assertIn("wind 10 mph.", info._open_meteo("Pune", 0, "imperial"))

    def test_fallback_keeps_the_chosen_units(self):
        fake, calls = self._get({"wttr.in": info.requests.RequestException("no wttr"),
                                 "geocoding-api": self.GEO, "api.open-meteo": self.METEO})
        with mock.patch.object(info.cfg, "OPENWEATHER_API_KEY", ""), mock.patch.object(info.requests, "get", fake):
            self.assertEqual(info.weather("Pune", 0, "imperial"),
                             "In Pune it's clear sky, 77°F (feels like 77°F), humidity 40%, wind 10 mph.")
        self.assertTrue(any("wttr.in" in url for url in calls))
        self.assertTrue(any("api.open-meteo.com" in url for url in calls))

    def test_weather_tool_passes_the_setting(self):
        ctx = mock.Mock(desktop=True)
        ctx.setting = lambda key: {"default_city": "Pune", "weather_units": "imperial"}[key]
        with mock.patch.object(info, "weather", lambda city, days, units="metric": f"{city}|{days}|{units}"):
            self.assertEqual(registry.tools["weather"].func(ctx, city="", days=1), "Pune|1|imperial")


class EmailTests(unittest.TestCase):
    def setUp(self):
        self.m = Memory(":memory:")
        for name, address in (("Ritesh Kumar", "rg@example.com"), ("Ritesh Patil", "rp@example.com"), ("Priya Shah", "priya@example.com"), ("Amit", "")):
            self.m.upsert_contact(name, address, "12345678")
        self.mail = email_service.EmailService(self.m)
        for key, value in (("EMAIL_ADDRESS", "me@example.com"), ("EMAIL_APP_PASSWORD", "x")):
            patcher = mock.patch.object(email_service.cfg, key, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.smtp = mock.MagicMock()
        self.smtp.__enter__.return_value.send_message.return_value = {}
        patcher = mock.patch.object(email_service.EmailService, "_smtp", lambda _: self.smtp)
        patcher.start()
        self.addCleanup(patcher.stop)

    @property
    def sent(self):
        return [c.args[0] for c in self.smtp.__enter__.return_value.send_message.call_args_list]

    def test_recipients(self):
        self.assertEqual(self.mail.resolve("priya and ritesh patil").addresses, ["priya@example.com", "rp@example.com"])
        self.assertEqual(self.mail.resolve("ritesh at example dot com").addresses, ["ritesh@example.com"])
        self.assertIn("Which ritesh", self.mail.resolve("ritesh").problem)
        for unknown in ("zed", "amit"):
            self.assertIn("e-mail address", self.mail.resolve(unknown).problem)

    def test_send(self):
        self.assertIn("sent to Priya", self.mail.send("priya", "Hello\nBcc: evil@example.com", "नमस्ते"))
        self.assertEqual(self.sent[0]["Subject"], "Hello Bcc: evil@example.com")        # stays one line, adds no recipient
        self.assertIsNone(self.sent[0]["Bcc"])

    def test_nothing_is_dropped_silently(self):
        self.assertIn("nobody", self.mail.send("priya", "s", "b", cc="nobody"))
        self.assertIn("can't find", self.mail.send("priya", "s", "b", attachments=["C:/nope.txt"]))
        self.assertEqual(self.sent, [])

    def test_strange_messages(self):
        import email

        for raw, text in ((b"Content-Type: text/plain; charset=x-unknown-9\r\n\r\nplain", "plain"),
                          (b"Content-Type: multipart/mixed; boundary=B\r\n\r\n--B\r\nContent-Type: text/html\r\n\r\n<style>p{}</style><p>Big &amp; good</p>\r\n--B", "Big & good"),
                          (b"\r\n", ""), (b"Content-Type: multipart/mixed\r\n\r\nbroken", "")):
            self.assertEqual(self.mail._body(email.message_from_bytes(raw)).strip(), text)


class FileTests(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp(dir=helpers.TEMP))

    def test_never_overwrites(self):
        names = [files.write_text_file("notes", str(i), str(self.dir)).name for i in range(3)]
        self.assertEqual(names, ["notes.txt", "notes (2).txt", "notes (3).txt"])
        self.assertEqual((self.dir / "notes.txt").read_text(), "0")

    def test_names_cannot_leave_the_folder(self):
        for name in ("../../evil.txt", "..\\evil.txt", "C:\\evil.txt", "a/b.txt", "con", "x" * 500):
            p = files.write_text_file(name, "x", str(self.dir))
            self.assertEqual(p.parent.resolve(), self.dir.resolve(), name)

    def test_important_folders_cannot_be_deleted(self):
        for p in (Path.home(), Path(Path.home().anchor), helpers.ROOT, helpers.ROOT.parent, self.dir / "missing"):
            self.assertTrue(files.why_not_delete(p), p)
        if os.name == "nt":
            self.assertTrue(files.why_not_delete(Path(os.environ["SystemRoot"]) / "notepad.exe"))

    def test_find(self):
        for n in ("My_Budget-2026.xlsx", "budget.txt", "other.txt"):
            (self.dir / n).write_text("x")
        found = [p.name for p in files.find_files("budget", folder=str(self.dir))]
        self.assertEqual(found, ["budget.txt", "My_Budget-2026.xlsx"])      # the exact name first
        self.assertEqual([p.name for p in files.find_files("2026 budget", "xlsx", str(self.dir))], ["My_Budget-2026.xlsx"])


def silent_worker(jobs, events):
    """Stands in for the speech process: "speaks" for as many milliseconds as the text says."""
    while (job := jobs.get()) is not None:
        job_id, text, _ = job
        if text == "crash":
            os._exit(3)
        time.sleep(int(text) / 1000)
        events.put(("done", job_id, ""))


class SpeechTests(unittest.TestCase):
    def test_speaking(self):
        states, errors = [], []
        s = Speaker(lambda key: 1, on_state=states.append, on_error=errors.append, worker=silent_worker)
        self.addCleanup(s.shutdown)

        def wait():
            end = time.time() + 15
            while s.is_speaking and time.time() < end:
                time.sleep(0.01)
            self.assertFalse(s.is_speaking)
            time.sleep(0.05)

        for _ in range(3):                                  # the original spoke only the first time
            s.speak("20")
            wait()
        self.assertEqual(states, [True, False] * 3)
        s.speak("9000")
        t0 = time.time()
        self.assertTrue(s.stop())
        self.assertLess(time.time() - t0, 2)
        self.assertTrue(s.spoke_since(t0 - 1))
        self.assertFalse(s.spoke_since(time.time() + 1))
        s.speak("crash")                                    # a crash is reported once, then it works again
        wait()
        s.speak("20")
        wait()
        self.assertEqual(len(errors), 1)

    def test_long_texts_are_split(self):
        parts = split_sentences("One sentence here. " * 100)
        self.assertGreater(len(parts), 3)
        self.assertLess(max(map(len, parts)), 600)
        self.assertEqual(split_sentences(""), [])


class MicrophoneTests(unittest.TestCase):
    def test_no_microphone(self):
        states = []
        listener = Listener(lambda k: "", lambda *a: None, states.append, lambda t: False)
        with mock.patch.object(Listener, "available", staticmethod(lambda: (False, "No microphone found"))):
            listener.start()
            self.assertFalse(listener.continuous)           # so the hands-free switch can go back to "off"
        self.assertEqual(states, ["error:No microphone found"])

    def test_quick_restart_has_one_session(self):
        listener = Listener(lambda k: "", lambda *a: None, lambda s: None, lambda t: False)
        running = []

        def capture(stop, phrases):
            running.append(stop)
            stop.wait(5)
            phrases.put(None)

        with mock.patch.object(Listener, "available", staticmethod(lambda: (True, "mic"))), mock.patch.object(listener, "_capture_loop", capture):
            for _ in range(3):
                listener.start()
                listener.stop()
            listener.start()
            time.sleep(0.1)
            self.assertEqual([s.is_set() for s in running], [True, True, True, False])
            listener.stop()


class MusicTests(unittest.TestCase):
    def test_unplayable_files_are_skipped(self):
        folder = Path(tempfile.mkdtemp(dir=helpers.TEMP))
        for i in range(1500):                               # more than Python's recursion limit
            (folder / f"broken {i}.mp3").touch()
        (folder / "good song.mp3").touch()
        player = MusicPlayer(lambda key: str(folder))
        mixer = mock.Mock()
        mixer.music.load.side_effect = lambda p: None if "good" in p else (_ for _ in ()).throw(RuntimeError("bad file"))
        mixer.music.get_busy.return_value = True
        player._mixer = lambda: mixer
        with mock.patch("services.media.log"):
            self.assertEqual(player.play(), "Playing good song")
        self.assertTrue(player.loaded)
        self.assertEqual(player.control("pause"), "Music paused.")
        self.assertTrue(player.loaded)
        self.assertEqual(player.control("stop"), "Music stopped.")
        self.assertFalse(player.loaded)
        self.assertIn("couldn't find", player.play("zzzzqqqq"))


if __name__ == "__main__":
    unittest.main()
