# Waste report written with every coding-bench run (T38)

## What changed
`scripts/bench/run_coding_bench.py` `finish_run` now calls `scripts/bench/waste_report.py` on the run's own folder
(`data/bench/runs/<run>/`, nothing else is read) after `summary.md`:

- `waste.json`: the numbers of `report_json` (per turn and in total), plus `pass_rate` (passed / ran), `passed`,
  `ran`, `label` and `summary` (the run totals below);
- `waste.md`: the Markdown report (`format_report`), titled with the run, label and passed / ran;
- `record.json` gains `"waste"`: turns, calls, steps, generation seconds and tokens (in all and per turn), harness
  overhead and avoidable generation (seconds and share of the generation) and the count of every avoidable-step
  pattern. `format_record` prints one line from it;
- with `--baseline`, the totals are printed next to the baseline run's (read from its `record.json`, else its
  `waste.json`). This table is informative only: the gate and the exit code are unchanged;
- one `WASTE:` line on screen. A run with no traces writes nothing and prints nothing. `--no-waste-report` turns it
  off. If the report fails, a note goes to stderr and the exit code stays the same.

Turns are named by the result row whose `artifacts` is their folder (with `#<repeat>` for repeats, as
`--label` does in `waste_report.py`), so the per-turn outcome (pass / fail) appears in the report.
The task folders are found the same way `profile_runs.load_dir` finds them.

## Cost (measured 2026-12-01)
Method: a synthetic run with the shape of a full v2 run (32 task folders, 60 model calls each with their tool
records, 0.52 MB of traces) in the scratchpad. `write_run_report` timed 5 times with the engine Python
(`chatbot_llm`); CPU only, no GPU, no model.

| | value |
|---|---:|
| import of waste_report (lazy, only at the end of a run) | 0.046 to 0.056 s |
| write_run_report, 32 turns / 1920 calls (two sessions of 5) | 0.021 to 0.032 s |
| waste.json size | 48 KB |

A v2 run takes hours, so this adds nothing measurable to it. Importing `run_coding_bench` costs the same as before,
because `waste_report` is imported only inside `finish_run`.
