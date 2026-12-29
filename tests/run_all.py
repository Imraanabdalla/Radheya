"""
Runs all test files at the same time, each in its own process:   python tests/run_all.py
(One after another:   python -m unittest discover -s tests)
"""

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def run(path: Path, coverage_env=None) -> tuple[Path, float, subprocess.CompletedProcess]:
    t0 = time.time()
    # With "discover", a file whose packages are missing counts as skipped.
    command = [sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-p", path.name]
    cwd = HERE
    env = {**os.environ, "PYTHONPATH": str(HERE)}
    if coverage_env is not None:
        command = [sys.executable, "-X", "utf8", "-m", "coverage", "run",
                   "-m", "unittest", "discover", "-s", "tests", "-p", path.name]
        cwd = ROOT
        env.update(coverage_env)
    done = subprocess.run(command, cwd=cwd, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env=env)
    return path, time.time() - t0, done


def unittest_summary(result: subprocess.CompletedProcess) -> str:
    lines = result.stderr.strip().splitlines()
    for line in reversed(lines):
        if re.fullmatch(r"(?:OK|FAILED)(?: \([^)]*\))?", line):
            return line
    return lines[-1] if lines else "no output"


def status_for(result: subprocess.CompletedProcess) -> str:
    """Preserve failure status and make unittest's skipped cases visible."""
    if result.returncode:
        return "FAIL"
    summary = result.stderr.strip().splitlines()
    last = unittest_summary(result)
    skipped = re.search(r"\bskipped=(\d+)\b", last)
    if skipped and int(skipped.group(1)):
        ran = next((re.match(r"^Ran (\d+) tests? in ", line) for line in summary
                    if line.startswith("Ran ")), None)
        if ran and int(ran.group(1)) == int(skipped.group(1)):
            return "SKIP"
        return "ok+SKIP"
    return "ok"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--coverage", action="store_true", help="Measure and report test coverage.")
    parser.add_argument("--pattern", default="test_*.py", help="Test file pattern (default: test_*.py).")
    args = parser.parse_args()
    coverage_env = None
    output = None
    if args.coverage:
        if importlib.util.find_spec("coverage") is None:
            parser.error("Install optional tooling with python -m pip install -r requirements-coverage.txt")
        reports = ROOT / "coverage-reports"
        reports.mkdir(exist_ok=True)
        output = Path(tempfile.mkdtemp(prefix="run-", dir=reports))
        coverage_env = {"COVERAGE_FILE": str(output / ".coverage"),
                        "COVERAGE_RCFILE": str(ROOT / ".coveragerc")}
    files = sorted(HERE.glob(args.pattern))
    if not files:
        parser.error("No matching test files.")
    failed = False
    with ThreadPoolExecutor(max_workers=4) as pool:
        for file, seconds, result in pool.map(lambda path: run(path, coverage_env), files):
            failed |= result.returncode != 0
            last = unittest_summary(result)
            print(f"{status_for(result):<7} {file.name:<20} {seconds:5.1f}s  {last}")
            if result.returncode:
                print(result.stderr)
    if output is not None:
        env = {**os.environ, **coverage_env}
        cmds = [["combine", "--keep"], ["report"], ["xml", "-o", str(output / "coverage.xml")],
                ["html", "-d", str(output / "html")]]
        for command in cmds:
            rc = subprocess.run([sys.executable, "-m", "coverage", *command], cwd=ROOT, env=env).returncode
            failed |= rc != 0
            if rc and command[0] == "combine":
                break
        print(f"Coverage output: {output}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
