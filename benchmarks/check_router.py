"""Scoring controls, separate from ordinary project tests."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from types import SimpleNamespace

from .common import CLOCK, isolated, timing
from .router import load, main, score


class RouterControls(unittest.TestCase):
    def test_positive_and_wrong_arguments(self):
        case = {"tool": "volume", "args": {"value": 1}}
        route = SimpleNamespace(tool="volume", args={"value": 1})
        self.assertEqual(score(case, route)["errors"], [])
        for args in ({"value": True}, {"value": 2}, {"value": 1, "extra": 3}, {}):
            route.args = args
            self.assertEqual(score(case, route)["errors"], ["arguments"])
        route.tool = "brightness"
        self.assertFalse(score(case, route)["route"])
        self.assertFalse(score({"tool": None}, route)["no_match"])
        self.assertTrue(score({"tool": None}, None)["no_match"])
        self.assertFalse(score(case, None)["arguments"])

    def test_time_phrases_use_the_benchmark_clock(self):
        with isolated():
            from core import timeparse
            self.assertEqual(timeparse.datetime.now(), CLOCK)
            due, _ = timeparse.parse_when("tomorrow at 9 am")
            self.assertEqual(due.isoformat(), "2026-02-04T09:00:00")

    def test_failure_is_reported_and_the_next_case_runs(self):
        with TemporaryDirectory() as folder:
            out = Path(folder) / "result"
            cases = [{"id": "missed", "text": "Next", "tool": "music_control", "args": {"action": "next"}},
                     {"id": "idle", "text": "Next", "tool": None}]
            with patch("sys.argv", ["router", "--out", str(out)]), patch("benchmarks.router.load", return_value=cases):
                self.assertEqual(main(), 1)
            report = json.loads((out / "results.json").read_text(encoding="utf-8"))
            self.assertEqual(report["scores"]["route"], {"passed": 1, "eligible": 2})
            self.assertEqual(report["rows"][0]["errors"], ["route", "arguments"])
            self.assertTrue(report["rows"][1]["no_match"])
            self.assertIn("missed (run 1)", (out / "report.md").read_text(encoding="utf-8"))

    def test_inputs_and_percentile(self):
        self.assertEqual(len(load()), 36)
        self.assertEqual(timing([{"ms": i} for i in range(20, 0, -1)]), {"median_ms": 10.5, "p95_ms": 19})


if __name__ == "__main__":
    unittest.main()
