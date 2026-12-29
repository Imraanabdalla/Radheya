# Command benchmark

From the repository root, use Python 3.12 and a **new** output directory.

```sh
python -m benchmarks.router --out router-results
python -m benchmarks.check_router
```

The first command needs only the standard library and this checkout. It calls `core.router.match` once per example. No assistant, tools, account or network are used. Radheya settings use temporary storage and skip the local environment file. The parser sees 3 February 2026 at 10 am local time. The second command tests the scorer independently. Neither runs under `tests/run_all.py`.

## Format and scoring

`commands.json` contains a version and a nonempty list of cases. In version 1 each case has a unique string `id`, a command `text` and a `tool`. For a match, supply the tool name and the complete `args` object. The optional `playing` flag defaults to false. Use `"tool": null` without arguments when the router should defer. For example, a compound command may be split later by the assistant.

```json
{"version":1,"cases":[
  {"id":"active","text":"Next","playing":true,"tool":"music_control","args":{"action":"next"}},
  {"id":"idle","text":"Next","tool":null}
]}
```

Check the expected result against the task before running. Keep existing labels stable when comparing revisions. The report includes the exact dataset digest. The route score includes both matches and abstentions. Positive cases also require the expected tool for argument credit. Argument comparison ignores key order and preserves JSON types and extra fields.

`results.json` contains row observations and eligible counts. `report.md` summarizes failures and timing. A failed check returns exit code 1 after writing the reports. Invalid options return 2. Use `--runs 3` to repeat the dataset in one process. The timer measures the router call with a monotonic clock, excluding setup and scoring. The first pass includes cold regex compilation. The p95 is the nearest rank, rounded up. Compare correctness across fresh runs without comparing dates or durations. This small synthetic set does not measure field accuracy or completed tasks.
