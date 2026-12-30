"""Every command in docs/commands.md has to work the way the page says."""

import re
import unittest
from pathlib import Path

import helpers  # noqa: F401  (keeps the tests away from your own settings)
import tools  # noqa: F401  (registers the tools)
from core.router import match
from core.tools import registry

DOCS = Path(__file__).resolve().parent.parent / "docs"
ROW = re.compile(r"^\| (`.+?) \| .+ \| `(\w+)` \|$", re.M)


class CommandListTests(unittest.TestCase):
    def setUp(self):
        page = (DOCS / "commands.md").read_text(encoding="utf-8")
        self.rows = ROW.findall(page)
        self.assertEqual(len(self.rows), sum(line.startswith("| `") for line in page.splitlines()), "a row has the wrong format")

    def test_commands_go_to_the_tool_on_the_page(self):
        for cell, tool in self.rows:
            self.assertIsNotNone(registry.get(tool), tool)
            for phrase in re.findall(r"`([^`]+)`", cell):
                with self.subTest(phrase=phrase):
                    route = match(phrase)
                    self.assertIsNotNone(route, "not understood without AI")
                    self.assertEqual(route.tool, tool)

    def test_star_marks_what_the_ai_does_first(self):
        for cell, _ in self.rows:
            for phrase in re.findall(r"`([^`]+)`", cell):
                with self.subTest(phrase=phrase):
                    self.assertEqual(match(phrase).llm_preferred, "**\\***" in cell)

    def test_desktop_only_commands_are_marked(self):
        page = (DOCS / "commands.md").read_text(encoding="utf-8")
        on_pc = False
        for line in page.splitlines():
            if line.startswith("## "):
                on_pc = "🖥" in line
            row = ROW.match(line)
            if row:
                with self.subTest(line=line):
                    self.assertEqual(registry.get(row.group(2)).desktop, on_pc or "🖥" in row.group(1))


if __name__ == "__main__":
    unittest.main()
