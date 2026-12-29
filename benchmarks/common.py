"""Shared, account-free benchmark setup and reporting."""
import argparse
import hashlib
import json
import math
import os
import platform
import statistics
import subprocess
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
CLOCK = datetime(2026, 2, 3, 10, 0)


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return CLOCK if tz is None else CLOCK.replace(tzinfo=timezone.utc).astimezone(tz)


@contextmanager
def isolated():
    # Called before importing Radheya. No user defaults, API keys or existing database.
    keep = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "TEMP", "TMP", "TMPDIR") if k in os.environ}
    with TemporaryDirectory(prefix="radheya-bench-") as folder:
        with patch.dict(os.environ, dict(keep, HOME=folder, USERPROFILE=folder,
                                        RADHEYA_DATA_DIR=folder, RADHEYA_SKIP_DOTENV="1"), clear=True):
            from core import timeparse
            with patch.object(timeparse, "datetime", FixedTime):
                yield


def parser(description):
    cli = argparse.ArgumentParser(description=description)
    cli.add_argument("--out", type=Path, required=True, help="new report folder")
    cli.add_argument("--runs", type=int, default=1)
    return cli


def git(*args):
    try:
        return subprocess.check_output(["git", *args], cwd=HERE.parent, stderr=subprocess.DEVNULL,
                                       text=True, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        return None


def metadata(dataset, runs, mode, model):
    from config.settings import APP_VERSION
    return dict(version=APP_VERSION, revision=git("rev-parse", "HEAD"), mode=mode, model=model,
                date=datetime.now(timezone.utc).isoformat(), clock=CLOCK.isoformat(), runs=runs,
                dataset=dataset.name, sha256=hashlib.sha256(dataset.read_bytes()).hexdigest(),
                hardware=f"{platform.system()} {platform.release()} / {platform.machine()} / {os.cpu_count()} CPUs",
                python=platform.python_version())


def timing(rows):
    ms = sorted(r["ms"] for r in rows)
    return {"median_ms": statistics.median(ms), "p95_ms": ms[math.ceil(.95 * len(ms)) - 1]}


def save(out, meta, rows, measures, limits, extra=()):
    totals = {}
    for key in measures:
        values = [r[key] for r in rows if r.get(key) is not None]
        totals[key] = {"passed": sum(values), "eligible": len(values)}
    elapsed = timing(rows)
    report = dict(schema=1, metadata=meta, scores=totals, timing=elapsed, limits=limits, rows=rows)
    lines = ["# Radheya benchmark", "", *(f"- {k} · {v}" for k, v in meta.items()), "",
             "| Check | Passed | Eligible |", "|---|---:|---:|"]
    lines.extend(f"| {k} | {v['passed']} | {v['eligible']} |" for k, v in totals.items())
    lines += ["", f"Median {elapsed['median_ms']:.4f} ms · p95 {elapsed['p95_ms']:.4f} ms", "",
              *extra, "", "## Failed checks", ""]
    failures = [f"- {r['id']} (run {r['run']}) · {', '.join(r['errors'])}" for r in rows if r["errors"]]
    lines += failures or ["None."]
    lines += ["", "## Limits", "", *limits, ""]
    out.mkdir(parents=True, exist_ok=False)
    (out / "results.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"{len(rows)} observations, {len(failures)} with failures. See {out / 'report.md'}")
    return int(bool(failures))


def check_options(cli, args):
    if args.out.exists() or not 1 <= args.runs <= 100:
        cli.error("Choose a new output directory and 1 to 100 runs.")
