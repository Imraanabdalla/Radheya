"""Measure core.router.match without starting the assistant or executing its choices."""
import json
from time import perf_counter_ns

from .common import HERE, check_options, isolated, metadata, parser, save

DATA = HERE / "commands.json"


def load(path=DATA):
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1 or not isinstance(data.get("cases"), list) or not data["cases"]:
        raise ValueError("Expected a nonempty version 1 dataset")
    seen = set()
    for row in data["cases"]:
        if (set(row) - {"id", "text", "tool", "args", "playing"}
                or not all(isinstance(row.get(k), str) and row[k].strip() for k in ("id", "text"))
                or row["id"] in seen or "tool" not in row
                or not isinstance(row.get("playing", False), bool)):
            raise ValueError("Invalid command or duplicate id")
        if row["tool"] is None:
            if "args" in row:
                raise ValueError("A no-match cannot have arguments")
        elif not isinstance(row["tool"], str) or not row["tool"] or not isinstance(row.get("args"), dict):
            raise ValueError("A match needs a tool and arguments")
        seen.add(row["id"])
    return data["cases"]


def score(case, route):
    expected = case["tool"]
    tool = route.tool if route else None
    args = route.args if route else None
    right = expected == tool
    checks = dict(route=right, positive=right if expected else None, no_match=right if not expected else None,
                  arguments=(right and json.dumps(args, sort_keys=True) == json.dumps(case["args"], sort_keys=True))
                  if expected else None)
    return dict(**checks, actual=dict(tool=tool, args=args),
                errors=[key for key in ("route", "arguments") if checks[key] is False])


def main():
    cli = parser(__doc__)
    args = cli.parse_args()
    check_options(cli, args)
    cases = load()
    rows = []
    with isolated():
        from core.router import match
        meta = metadata(DATA, args.runs, "rules / single route", "none")
        for run in range(1, args.runs + 1):
            for case in cases:
                start = perf_counter_ns()
                try:
                    result = match(case["text"], music_playing=case.get("playing", False))
                except Exception as exc:
                    elapsed = perf_counter_ns() - start
                    row = score(case, None)
                    row.update(route=False, errors=[type(exc).__name__])
                    row["positive" if case["tool"] else "no_match"] = False
                else:
                    elapsed = perf_counter_ns() - start
                    row = score(case, result)
                rows.append(dict(id=case["id"], run=run, ms=elapsed / 1e6, **row))
    return save(args.out, meta, rows, ["route", "positive", "no_match", "arguments"],
                ["Only the single router call is timed, including first-use costs. No actions or models run.",
                 "Task completion, provider recovery, speech, resources, tokens and cost are unmeasured."])


if __name__ == "__main__":
    raise SystemExit(main())
