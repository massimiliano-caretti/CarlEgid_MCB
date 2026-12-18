# The evaluation lab (LAB-1)

The owner's goal: **the highest number of correct, verified, regression-free solutions per hour of use of the same
language model**. The lab measures this number, keeps every capability once it has been conquered, blocks a release
that loses one, and decides a candidate change by A/B. It is built on SG-4 (docs/REPLAY.md: replays, pinned cases, the
suite, the comparison by code, the Arena judge) and does not replace any of it. The code is in `engine/agents/lab/`.

Nothing runs by itself. An ordinary turn never imports the lab.

## The metric

- **verified**: a case passed, meaning its quality verdict meets its expectation, and its answer was decided by code or
  by the judge's agreeing votes. A pass that nobody could verify never counts.
- **verified correct solutions per hour** = verified cases / (the cases' wall seconds / 3600), counted per run **and per
  model**. A run that replays the cases of two models gives two points. Each point carries `task_set`, a fingerprint of
  its case ids. Two points can be compared only when they have the same model and the same task set (`headline.delta`).
- **regression**: a case that passed at its previous run and does not pass now.

Sources: SG-4's `data/replay/<user>/results.jsonl` (suite runs, and the lab's live and idle runs).

## The conquered cases (the ledger)

| Kind | Where | Runs | In the gate |
|---|---|---|---|
| `scripted` | `eval/lab/cases/*.json` (the project's own) and `<data>/lab/<user>/cases/*.json` (yours) | offline: the real ChatRunner with the scripted model | deterministic: a lost case blocks |
| `replay` | the SG-4 cases you pinned (`data/replay/<user>/cases.jsonl`) | on their model | listed as "needs a live run", never blocking |

A **scripted case** is an SG-4 case whose model replies are written down. The same replies must give the same result
on every version, because the case checks the code around the model: tools, permissions, files, checks and receipts.

```json
{"format": 1, "id": "write-and-read", "kind": "scripted", "title": "…", "expect": "not_worse", "note": "…",
 "source": {"request": "…", "options": {"effort": "fast", "language": "en"}, "chat": {}},
 "script": [{"content": "", "tool_calls": [{"name": "write_file", "arguments": {"path": "notes.txt", "content": "…"}}]},
            {"content": "Done."}],
 "deny": [],
 "baseline": {"…": "the SG-4 snapshot without ids, times or temporary paths", "script_overrun": 0}}
```

Every scripted call is allowed once, by its signature, except the tools listed in `deny`. Irreversible actions are
refused, as in every replay. Paths under the isolated engine's data folder are written `<path>` in the answer. A case
also fails when the engine asks the model more or fewer times than when its baseline was recorded
(`script_overrun`). New baselines: `python scripts/ci/check_lab_gate.py --record [ID ...]`.

**Offers.** A replay whose quality verdict is *better* is offered as a new case. This covers a fixed failure, where the
original did not finish or had more problems, as well as a plain improvement. You see the offer on the replay's card
(**Better than the original: keep it as a conquered case?**) and in the lab section. It becomes a case **only when you
click**. The replay's own turn is pinned with SG-4's pin, so the improved result becomes the baseline. A dismissed
offer is not shown again.

## The release gate

`python scripts/ci/check_lab_gate.py [--json] [--save] [--user ID] [--data-dir DIR]`. It is usable from scripts/ci in
the same way as check_release_notes.py. It runs in its own process, with an isolated engine: a temporary data folder,
the versioned settings only, and Ollama and ComfyUI on a closed port. It needs no model and no GPU, and it never writes
the live data. The only exception is `--save`, which appends the report to `<data>/lab/<user>/gates.jsonl`. Exit codes:
0 ok, 1 a lost case, 2 the gate could not run. On this machine it takes about 3 s of wall time and about 175 MB of RSS
for the 4 repository cases.

The report has this shape:
`{format, id, started_at, finished_at, seconds, version, ok, lost [{case_id, title, verdict, worse, regression, error}],
deterministic {cases, passed, verified, failed, errors, hours, verified_per_hour}, skipped [{case_id, reason:
tool_missing | no_baseline}], needs_live_run [{case_id, title, model, last_passed, last_verified, last_at}],
broken_files, per_case}`.

The gate is **not** wired into `.githooks/pre-push`. That is the owner's decision.

`--live --save` runs the pinned SG-4 cases on their model, in an isolated engine with the owner's settings. It uses the
GPU. Their results are appended to SG-4's results.jsonl and become points of the metric.

## A/B: propose, measure, keep only if better

`python scripts/eval/lab_ab.py --switch section.key [--off false] [--on true] [--cases scripted|pinned|all] [--live]
[--seed 42]`. The switch must be an existing settings key. Each arm runs in its own isolated engine (a child process),
with the switch set before the engine is built. Both arms use the same cases, the same model and the same seed. Each
case's two results are compared with SG-4's compare (OFF is the "before" side). The Arena judge decides the answers
only with `--live`, and only where code cannot decide.

| Decision | When |
|---|---|
| reject | some case is worse on **any** quality dimension |
| inconclusive | nothing is worse, but a case did not run on one arm |
| keep | nothing is worse and at least one case is better |
| no_gain | every case is the same |

Cost (first token, total time, tokens) is reported apart and never changes the decision. The verdict is written to
`<data>/lab/<user>/ab/<id>.json` as `{format, id, switch, off, on, live, model, seed, started_at, finished_at,
decision, worse_cases, better_cases, not_run, cost {verdict, seconds_off, seconds_on}, cases [...]}`. The script is
tooling only: it never changes code or settings.

## Unattended idle runs (OFF)

The `lab:` section of the settings has `idle_runs: false`, `idle_window: "01:00-06:00"`, `idle_max_minutes: 60` and
`idle_max_load_per_cpu: 0.5`. While `idle_runs` is false, `scripts/eval/lab_idle.py` exits at once: it starts
nothing and does not even ask the live engine.

When the owner turns it on, a timer may call the script during the night. A run starts only when all of these hold:

- the time is inside the window;
- tonight's budget is not spent (the runs are recorded in `<data>/lab/<user>/idle.jsonl`);
- nobody is chatting on the live CarlEgid (scripts/bench/live_chat_guard.py);
- the trials are neither paused by the owner nor running;
- the computer is not busy.

The run executes the gate, then the live cases, as child processes. It checks every 2 s and stops the child **at once**
when a chat starts, when the owner pauses, or when the budget ends.

## In the interface

The **Model Arena** page has an **Evaluation lab** section (`interface/js/components/model_arena_lab.js`, owner only),
which shows:

- the headline number, with its change and the runs as bars;
- the last gate, with **Run the gate now**;
- the offers;
- the conquered cases (deterministic, or needing a live run);
- the A/B verdicts;
- the idle runs' switch, read only and off.

## Routes (owner only)

| Method | Path | Answer |
|---|---|---|
| GET | `/api/lab` | `{metric {headline, series}, ledger, offers, gate, gate_running, ab, idle, problems}` |
| POST | `/api/lab/gate` | the gate's report (the gate runs check_lab_gate.py in a child process, one at a time per user) |
| POST | `/api/lab/offers/{replay}/pin` | `{expect}` returns the cases, as `GET /api/replay/cases` does |
| DELETE | `/api/lab/offers/{replay}` | `{dismissed}` |

## Files

Everything is under `<data>/lab/<user>/`, and `<user>` is `guest` without an account. Each file is plain JSON or JSON
Lines, is included in backups, and every object has `"format": 1`.

| File | Contents |
|---|---|
| `gates.jsonl` | the gate reports |
| `ab/<id>.json` | the A/B verdicts (the newest 100 are kept) |
| `idle.jsonl` | `{night, started_at, step, outcome: done \| stopped_chat \| stopped_pause \| stopped_budget, seconds, exit_code}` |
| `dismissed.json` | the dismissed offers |
| `cases/` | your own scripted cases |
