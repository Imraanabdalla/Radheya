"""Exercise the real runner entry point, not just its status parser."""
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest


class RunnerReportingTest(unittest.TestCase):
    def test_skips_and_failures_are_named(self):
        files = {
            "test_pass.py": """import unittest
class Passed(unittest.TestCase):
    def test_ok(self): self.assertTrue(True)
""",
            "test_missing.py": """import unittest
raise unittest.SkipTest('optional packages unavailable')
""",
            "test_mixed.py": """import unittest
class Mixed(unittest.TestCase):
    def test_ok(self): self.assertTrue(True)
    @unittest.skip('not applicable')
    def test_skip(self): pass
""",
            "test_failure.py": """import unittest
class Failed(unittest.TestCase):
    def test_fail(self): self.fail('intentional failure')
""",
        }
        runner = pathlib.Path(__file__).with_name("run_all.py")
        with tempfile.TemporaryDirectory() as temp:
            path = pathlib.Path(temp)
            shutil.copyfile(runner, path / runner.name)
            for name, content in files.items():
                (path / name).write_text(content, encoding="utf-8")
            result = subprocess.run([sys.executable, str(path / runner.name)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            rows = {line.split()[1]: line.split()[0] for line in result.stdout.splitlines()
                    if len(line.split()) > 1 and line.split()[1] in files}
            self.assertEqual(rows, {
                "test_pass.py": "ok",
                "test_missing.py": "SKIP",
                "test_mixed.py": "ok+SKIP",
                "test_failure.py": "FAIL",
            })
            (path / "test_failure.py").unlink()
            result = subprocess.run([sys.executable, str(path / runner.name)],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0)


if __name__ == "__main__":
    unittest.main()
