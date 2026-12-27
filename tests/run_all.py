"""
Runs all test files at the same time, each in its own process:   python tests/run_all.py
(One after another:   python -m unittest discover -s tests)
"""

import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def run(path: Path) -> tuple[Path, float, subprocess.CompletedProcess]:
    t0 = time.time()
    # With "discover", a file whose packages are missing counts as skipped.
    done = subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest", "discover", "-p", path.name], cwd=HERE, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", env={**os.environ, "PYTHONPATH": str(HERE)})
    return path, time.time() - t0, done


failed = False
with ThreadPoolExecutor(max_workers=4) as pool:
    for file, seconds, result in pool.map(run, sorted(HERE.glob("test_*.py"))):
        failed |= result.returncode != 0
        last = result.stderr.strip().splitlines()[-1:] or ["no output"]
        print(f"{'ok  ' if result.returncode == 0 else 'FAIL'} {file.name:<20} {seconds:5.1f}s  {last[0]}")
        if result.returncode:
            print(result.stderr)
sys.exit(failed)
