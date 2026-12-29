"""Combine the exact desktop and web coverage artifacts without overwriting inputs."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


def find_data(directory: Path) -> Path:
    found = sorted(p for p in directory.rglob(".coverage")
                   if p.is_file() and not p.is_symlink())
    if len(found) != 1:
        raise ValueError(f"{directory}: expected one combined .coverage file, found {len(found)}")
    return found[0].resolve()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("desktop", type=Path)
    parser.add_argument("web", type=Path)
    parser.add_argument("--output", type=Path, default=Path("coverage-combined"))
    args = parser.parse_args()
    try:
        data = [find_data(args.desktop), find_data(args.web)]
        if data[0] == data[1]:
            raise ValueError("Desktop and web artifacts must be distinct.")
        output = args.output.resolve()
        output.mkdir(parents=True, exist_ok=False)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    env = {**os.environ, "COVERAGE_FILE": str(output / ".coverage"),
           "COVERAGE_RCFILE": str(ROOT / ".coveragerc")}
    commands = [
        ["combine", "--keep", *(str(p) for p in data)],
        ["report"],
        ["xml", "-o", str(output / "coverage.xml")],
        ["html", "-d", str(output / "html")],
    ]
    for command in commands:
        result = subprocess.run([sys.executable, "-m", "coverage", *command],
                                cwd=ROOT, env=env)
        if result.returncode:
            return result.returncode
    return 0


if __name__ == "__main__":
    sys.exit(main())
