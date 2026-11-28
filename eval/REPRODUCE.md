# Reproducing CarlEgid's measurements

Every number CarlEgid publishes (docs/CLAIMS.md) comes from a pre-registered plan (eval/plans/) and a recorded run
(eval/results/<plan>/<run>.json). A third party can rerun any of them: this page says how. It is the independent
verification we cannot do ourselves (TODO.md LAUNCH PLAN L8.3).

## What a result records

Each result file holds, besides its numbers, its provenance: the plan's digest (an edited plan no longer matches its
old results), the git commit (and whether the tree was dirty), the Python / OS / machine and a digest of the
requirements, the digest of every model used, a digest of the settings (never their content). Rerun with the same
commit and model digests; a different machine is fine: the plans' thresholds are relative where speed is concerned.

## The experiments

| Plan | What it measures | Command | Needs |
|---|---|---|---|
| l2-whole-request | what a person waits for, by request class and load | `python bench/latency/whole_request_bench.py --model M` | the engine running, a free GPU |
| l3-coding | CarlEgid vs the same model in a minimal loop, vs other tools | `python scripts/bench/run_coding_bench.py --suite polyglot --model M` (CarlEgid), the same with `--minimal` and `--raw`, `--compare-tool DIR` for another tool's answers | the Polyglot exercises (local copy), the toolchains |
| l3-coding-behaviours | test integrity, root cause, answer language, honest final report of coding turns | `python scripts/eval/run_comprehension_eval.py --cases eval/coding_behaviour/cases.jsonl --model M` | the engine running, a free GPU |
| l5-area-paths | one checked end-to-end path per area (AREAS v1) | `python bench/latency/area_paths.py --plan v1 --model M` | the engine running |
| l5-area-paths-v2 | every area's checked path, per profile (the profile and the doctor read first) | `python bench/latency/area_paths.py --model M`, once per `features.profile` (minimal, coding, full) | the engine running (https; CARLEGID_AUTHORITY / CARLEGID_ENGINE when not the repository's own) |
| l6-soak | 72 h of mixed use, memory and file handles flat | `python bench/latency/soak.py --model M --hours 72 --pid PID` | the engine running (Linux) |

From a clean checkout, without any model, `python -m pytest tests/tooling/test_reproduce_commands.py` checks that
every command above exists.

## Rules a rerun keeps

- The plan is the one committed before the run; changing a number makes a new plan (a new id).
- Paired conditions on the same tasks, interleaved; the intervals are bootstrap (10 000 resamples, seed reported)
  or exact (McNemar, Wilson); several metrics of one plan are Holm-corrected.
- A test set is never used to tune: bench/suite_v2 tuned the coding harness, so it is a regression set, not a test.
- A result that misses its plan's thresholds is published too, as it is.
