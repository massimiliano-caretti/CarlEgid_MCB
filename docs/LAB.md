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

**Sets (EV-9).** Every case belongs to one set, its `"set"` field (in a scripted case's file, in a pinned case's line):

| Set | Meaning |
|---|---|
| `development` | a case the developer works on and looks at freely |
| `regression` | a case that must keep passing; the default of a case without a set (every case written before EV-9) |
| `unseen` | a held-out case: its content never reaches the development tooling |

An unseen case runs in the gate (a lost one blocks) and in the A/B, and nowhere else: SG-4's suite run skips it. Its
title, request, note, errors and chat are left out of `GET /api/lab`, `GET /api/replay/cases`, the gate's report (its
file, the page, the script's printout) and the A/B verdict: they keep its id, set and outcome. The code is
`engine/agents/lab/case_sets.py`.

**Offers.** A replay whose quality verdict is *better* is offered as a new case. This covers a fixed failure, where the
original did not finish or had more problems, as well as a plain improvement. You see the offer on the replay's card
(**Better than the original: keep it as a conquered case?**) and in the lab section. It becomes a case **only when you
click**: **Keep as a conquered case** (a regression case) or **Keep as an unseen case**. The replay's own turn is
pinned with SG-4's pin, so the improved result becomes the baseline. A dismissed offer is not shown again.

**From a diagnosis (EV-2).** When `diagnose_turn` (SG-3) diagnoses a past turn, its answer carries a **diagnosis**
card (`engine/agents/runs/diagnosis/cause.py`, `interface/js/components/replay_card_diagnosis.js`). Code names the
cause class from the findings the diagnosis already gathered, with no model call:

| Class | Evidence |
|---|---|
| `capability_unavailable` | something needed was not there: "not installed", "not available", "not loaded", "no module named", a model not found |
| `stale_context` | the prompt almost filled its window, a compaction failed, a file changed since it was read |
| `tool_failure` | a tool call failed and was never fixed, an unrecovered call, an error line |
| `wrong_answer` | everything ran but the result differs from the request: a length / resolution / frame rate told differently, quality lowered, cut short, a visual check with a problem, an unbacked claim, a failed receipt |
| `unknown` | no finding points anywhere |

Causation is `supported` when exactly one class has evidence and `uncertain` otherwise (several classes: the first in
the order of the table is named and the others are listed; or none). The model's text and the tool's schema are
unchanged. The card pins **only when you click** **Pin as a regression case** or **Pin as an unseen case**: SG-4's
pin of the diagnosed turn, with `expect: better` (a replay passes once it does better than the failure), the note
"Diagnosed: <class> (<causation>)" and the set. A temporary chat's turn is never offered.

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
broken_files, per_case, tasks {cases, sets, with_reference, rows, split_problems, smoke}}` (tasks: LAB-1b, below;
smoke only with `--task-smoke`).

The gate is **not** wired into `.githooks/pre-push`. That is the owner's decision.

`--live --save` runs the pinned SG-4 cases on their model, in an isolated engine with the owner's settings. It uses the
GPU. Their results are appended to SG-4's results.jsonl and become points of the metric.

### Task cases: real problems (LAB-1b)

The scripted cases guard the code around the model. Task cases measure whether problems get solved. A task case is a
coding problem graded by code: a repository snapshot, the request a user would write, and hidden tests the agent never
sees (`engine/agents/lab/task_cases.py`). They are read in place from the coding benchmark:

| Source | Cases | Reference solution |
|---|---|---|
| `bench/suite_v2/` | 32 | `solution/` of each task |
| `bench/suite_micro/` | 8 | `solution/` of each task |
| `bench/tasks/` (v1) | 8 | `eval/lab/task_references/v1/<task>/` (kept apart: the bench's folders and fingerprints stay untouched) |

**The split, registered before any run.** `eval/lab/task_split.json` lists the 48 case ids with their set, the rule and
the SHA-256 digest of the mapping: 21 development, 7 regression, 20 unseen. The rule hashes the id with a fixed salt:
unseen below 0.6, development below 0.8, regression above. The thresholds were set once, when the file was written,
from the counts only (0.5 gave 16 unseen, fewer than the 20 asked for); no result was seen. The four v2 tasks the
harness was tuned on (07, 10, 12, 19: the plans ca0-1h, ca0-trials4, ca0-lean3) and suite_micro, the harness's quick
iteration set, are always development. A case added later gets the same rule; a registered one never moves. The gate
reports a split whose digest or rule disagrees as a problem, and the report is then not ok.

**Unseen stays unseen, at the tooling.** The task files are in the public repository, so this is not secrecy. The
lab's tooling never shows an unseen case's title, request or errors: the gate's report and printout, the smoke, the A/B
verdict, the lab's page. A test fails when a tuning plan names an unseen task, when the split changes, or when a
listing carries an unseen title.

**In the gate.** The default gate lists the task cases per set (they need a model, so they never block it) and checks
the split. It stays offline and fast. `--task-smoke` adds the offline smoke, which needs no model: every untouched
repository must fail its hidden tests, and every reference must pass them. A wrong case blocks. It is slow: 22
minutes measured on 2026-12-19 with the computer under load (44 cases run, 4 skipped), because the v2 tasks build a
git history and include C, Go, Rust, Java and TypeScript builds and mutation tests; a task whose toolchain is missing
on the computer is listed "skipped" (here: Go and tsc). The same smoke runs alone with
`python scripts/eval/lab_tasks.py --smoke`.

**In the A/B.** `python scripts/eval/lab_ab.py --switch X --cases tasks [--only ID ...] [--live]` runs every task case
3 seeded times per arm (seeds 42, 43, 44 on both arms). Each run gets a fresh copy of the repository with its git
history and full access to that copy only. Irreversible actions are refused, as in every replay. Then the bench's own
grader runs the hidden tests. An arm is **worse** on a case when it passes fewer of the 3 runs, and better when it
passes more. Time is cost, kept apart. Offline, the model is the **reference agent**: a scripted model that reads the
files it replaces, writes the reference and stops. This checks the plumbing and gives the same verdict on every run.
A reference that deletes files fails with it (three v2 tasks). `--live` uses the real model, which needs the GPU and
the owner's go.

### The second encounter: does CarlEgid learn a repository? (LRN-R)

`eval/lab/task_pairs/` holds 15 pairs of task cases (30 tasks, the suite `pairs`). Both tasks of a pair work on the
same small repository. The second meets the pitfall or the local convention of the first: an error idiom
(`AppError(code)`, never `ValueError`), money in integer cents rounded half up, the test layout, a clock seam the
tests freeze, settings read through one function, logging instead of `print`, SQL with parameters, a command
registry, a message catalog in two languages, helpers that never change their argument, ranges that include both
ends, JSON through one serializer, a changelog line, one data folder, a naming prefix. The second task's repository
is the first's with the first's reference applied, and its hidden tests include the first's as regression.

Each task is graded by its hidden tests **and** by its conventions (`task.yaml` `conventions`: a path glob, a pattern
the project never writes, the files it skips). A solution that passes its tests but breaks a convention fails.
`task.yaml` `pair` holds the pair, the step and the lesson. A pair hashes as one case in the split, so its two tasks
share a set (12 pairs unseen, 2 regression, 1 development; added to `eval/lab/task_split.json` before any run, the 48
registered cases unchanged).

`python scripts/eval/lab_tasks.py --smoke --suite pairs` checks them offline: every untouched repository fails and
every reference passes, conventions included. `python scripts/eval/lab_ab.py --switch S --cases pairs --live` runs
them as an A/B, task 1 before task 2 in each arm. The two tasks of a pair use the same folder path for a seed, and
the project's own memory (`.carlegid/`, `agent.project_memory`) crosses from the first to the second; the lessons
from coding errors (`engine/coding/turn/lessons.py`) and the learned localization live in the arm's engine, which
lasts through both. The switches to compare on and off: `agent.project_memory` and `lab.learned_localization`. The
paired GPU run is the owner's: it is done when the second encounters show fewer repeated errors and convention breaks
with no case worse.

### The method-ranker pilot's problems (RSN-M2)

`eval/reasoning/pilot/` holds 12 more coding problems in the same v2 format (the suite `rsn`), written for RSN-M2 only
(plan `eval/plans/rsn-m2-pilot.yaml`, runner `scripts/eval/reasoning_pilot.py`). They are **not** lab task cases: the
lab's discovery never lists that folder and the split never holds them, so the registered split stays as
it is. `scripts/eval/lab_tasks.py` prepares, runs and grades them like the others (`EXTRA_SUITES`), and its `run_task`
takes an optional per-run cap (`cap_s`): at the cap the working copy is kept as it was, the turn is stopped and the
writes after the cap are put back, so only the work done within the cap is graded. Four problems carry a `decoy/`
(the obvious method's solution, which fails their hidden tests); `tests/tooling/test_reasoning_pilot_tasks.py` checks
every grader offline (start fails, reference passes, decoy fails) and that nothing leaks from or into the other sets.

## A/B: propose, measure, keep only if better

`python scripts/eval/lab_ab.py --switch section.key [--off false] [--on true] [--cases scripted|pinned|all] [--live]
[--seed 42]`. The switch must be an existing settings key. Each arm runs in its own isolated engine (a child process),
with the switch set before the engine is built. Both arms use the same cases, the same model and the same seed. Each
case's two results are compared with SG-4's compare (OFF is the "before" side). The Arena judge decides the answers
only with `--live`, and only where code cannot decide.

**Pre-registration (EV-9).** Before the first arm starts, the script writes down what the run measures, when it
stops and how it decides: `<data>/lab/<user>/ab/plans/<id>.json` (the verdict's id) holds `{format, id, written_at,
switch, off, on, live, seed, case_kind, cases [{id, set, fingerprint}], metric, stop_rule, criteria, criteria_version,
fingerprint}`. The cases are named by id, set and a hash only (an unseen case stays unseen). Each arm runs exactly the
planned cases. After the run the plan file and the cases are checked again (`engine/agents/lab/preregistration.py`).

| Decision | When |
|---|---|
| inconclusive | the plan is missing or changed during the run, or a planned case was edited (a new baseline is a new criterion): always, whatever the cases say |
| reject | some case is worse on **any** quality dimension, or an **unseen** case ran OFF and has no result ON |
| inconclusive | nothing is worse, but a case did not run on one arm, or an arm failed (the run is incomplete) |
| keep | nothing is worse, no unseen case is lost, and at least one case is better |
| no_gain | every case is the same |

Cost (first token, total time, tokens) is reported apart and never changes the decision. The verdict is written to
`<data>/lab/<user>/ab/<id>.json` as `{format, id, switch, off, on, live, model, seed, started_at, finished_at, plan {id,
fingerprint}, decision, worse_cases, better_cases, not_run, unseen_lost, problems [plan_missing | plan_changed |
cases_changed | incomplete], sets {<set>: {cases, worse, better, not_run}}, cost {verdict, seconds_off, seconds_on},
cases [...]}`; an arm that fails still writes an inconclusive verdict (exit 2). The script is tooling only: it never
changes code or settings.

**What the strategy selector reads (LAB-2c).** Both arms read the same read-only copies of what the selector decides
from: the user's `data/solution_costs.json` (a snapshot file outside the isolated engine, mode 444, given to the
selector by `CARLEGID_SELECTOR_SNAPSHOT`, so the arms' own turns never change it), the lab's A/B verdicts and release
gates, and LAB-4's verified fixes. So `--switch lab.strategy_selector` tests the selector's real picks. Route,
delegation, team and arena have no setting of their own; their A/B runs on the pseudo-switches
`lab.strategy_force.<dimension>`, for example `--switch lab.strategy_force.route --off '"normal"' --on '"deep"'` or
`--switch lab.strategy_force.arena --off '""' --on '"unused"'`. The isolated engine forces that arm on every coding
turn of the arm, also with the selector off. "" means not forced (the default); never set them by hand.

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

## The strategy selector (LAB-2, OFF)

`lab.strategy_selector: false` and `lab.strategy_explore_share: 0.05`. The code is in `engine/agents/strategy/selector/`.
It generalises harness auto (`engine/agents/strategy/harness_choice.py`) to every strategy of a coding turn. Each turn
is scored on this lab's metric, verified solutions per hour, per **model x kind of coding task (bug | change) x
machine**.

**Measured always, also with the switch off.** Every coding turn's entry in `data/solution_costs.json`
(`engine/agents/runs/solution_cost.py`) now also carries `kind`, `machine` and `arms`. The arms are the strategies
the turn ran with:

| Strategy | Arms compared | Decided by the selector |
|---|---|---|
| route | `normal`, `deep` (an automatic effort estimated normal) | yes: raised to deep before the turn's context |
| harness | `full`, `lean` | only with `agent.harness: auto`; no decision = harness auto's own choice |
| search | `none`, `best_of_n`, `tree_search` | yes, among the arms the settings allow (tree search only when `agent.tree_search` is on, at deep effort) |
| delegation | `unused`, `used` | the gate of `delegate_task` / `delegate_parallel` |
| arena | `unused`, `used` | the gate of `arena` (run) |
| plan | `direct`, `plan_first` | yes (LAB-2b): the turn's plan gate, no file written before `update_todos` holds the plan |
| heavy | `off`, `on` | never: heavy mode runs only at an effort the user chose |
| team | `unused`, `used` | never: `team_task` asks the user every time |

**Plan first or direct (LAB-2b, EV26-01).** Plan first is the plan gate of the coding turn
(`engine/coding/strategies/procedure_gates.py`, `agent.plan_gate`). The gate adds a note and refuses every file write
until `update_todos` holds the plan, then the edits go on in the same turn. There is no extra model call, no new tool
and no approval to wait for. Direct work starts the edits straight away. The procedure gates mark the arm the turn
really ran with (`plan_arm` on the loop), so the entry measures what happened:

- `plan_first`: the gate applied and `update_todos` could be called;
- `direct`: no gate;
- `explicit`: the user chose plan mode (the chat's "Plan first" switch or an approved plan). It is recorded and never
  compared.

The baseline is today's rule: plan first on a task the difficulty estimate marks for a plan, with `agent.plan_gate`
on; otherwise direct. Plan first is an arm only while `agent.plan_gate` is on. The selector decides this strategy only
for a request long enough for the written analysis (`agent.initial_analysis_min_words`, the same test). A short
request, a resumed turn, a work question, a read-only turn and the user's plan mode always keep today's rule. A
rejected A/B of `agent.plan_gate` bars plan first.

A regenerated answer or undone changes amend the entry as before: an accepted turn becomes failed.

**Quality after delivery (EV-7, measured always).** Each entry also records what happened after the turn
(`engine/agents/runs/delivery_outcome.py`), at most one outcome, counted once:

| Outcome | When |
|---|---|
| `accepted` | the user approved it explicitly: a thumbs up on the turn's answer, or "accept everything" of its restore point in the editor's review. Removing the thumbs up (or a thumbs down) withdraws it |
| `reopened` | within 3 days the same problem came back: the request was regenerated, or a later coding turn changed at least one of the same files **and** met at least one of the same failing tests or error signatures. A later edit of the same files with no shared failure is not a reopening. Final once set |
| unknown | no signal: never counted as a success |

The files and failures a turn is matched on are kept as short one-way hashes (`delivered`), never as paths or text. A
temporary chat's turn has no entry and its ratings change nothing. With `agent.trajectory_labels` on, the turn's label
carries the same outcome and the export writes `after_delivery` (unknown when absent). `GET /api/system/performance`
("solutions") reports the counts and the follow-up coverage (the share of delivered turns with a known outcome).

**Score.** The score of an arm is its verified turns divided by the hours of all its counted turns. Accepted
(a change whose last test run passed) counts as verified, unless its problem was reopened after delivery. Failed turns
add their seconds to the hours. Turns that changed nothing, and interrupted turns, are left out. An explicit
acceptance does not make an unverified turn verified: verification is by code.

**Decision: quality first, then speed (LAB-2c).** The old behaviour is the baseline arm. Another arm replaces it only
by the lab's one rule, `engine/agents/lab/decision_rule.py`, the same for every strategy and for the extra agents (and
for the trial wrappers' verdicts, OFF-Q). All of these must hold, in this order:

0. **Evidence.** A paired lab A/B of that arm whose newest verdict is `keep` or `no_gain` (allow by evidence). An arm
   never tested is never chosen, nor explored, whatever its numbers. The turns of the arms are observational (their
   requests differ); the paired A/B is what makes the comparison fair.
1. **Pass rate.** Its observed pass rate is at least the baseline's.
2. **Non-inferiority.** The one-sided 95% upper bound of p_base − p_cand is below δ = 0.05, fixed in advance
   (Newcombe's hybrid score interval with Wilson bounds). With every turn verified this needs about 52 turns of each
   arm; with a pass rate near 0.6, several hundred. Quality is never traded for speed.
3. **Speed.** Only then, more verified solutions per hour by the one-sided exact test of two Poisson rates, at fixed
   looks only: the first 8, 16, 32, 64, 128, 256 or 512 turns of each arm (the largest both reached). Its α of 0.05 is
   split over the 7 looks and the 7 comparisons a plan makes (route, harness, two search arms, plan, delegation,
   arena): about 0.001 per test. So the decision only changes at a look, and a test re-run on every turn cannot
   switch more than 5% of the time when nothing differs (a simulation in the tests: 0% against about 18% for the
   previous rule, a per-hour test at 0.05 on every turn).
4. **Watch.** After a switch, a one-sided Bernoulli CUSUM watches the chosen arm's later turns. When its pass rate
   falls about 0.1 below the rate that decided, the pick reverts to the baseline, with a line in the plan's ledger.
   A lost case at the last release gate reverts every measured pick too ("measured picks reverted: ..."), not only the
   exploration.

Steps 1 and 2 read the same look as step 3. Before LAB-2c a faster arm with a lower pass rate could win (lean 6/8 at 3
min over full 8/8 at 15 min); now it never does.

An extra agent (delegation, arena) runs unless working **without** it wins by the same rule against working with it
(its A/B is `lab.strategy_force.<agent> = unused`). Then the tool answers the model "not started: ... do the work
yourself". Without the measurement, or when it does not win, it runs as before: an arena that doubles the pass rate
is never blocked.

**Safe exploration.** On a share of the eligible turns, at most 0.2, the selector tries the less measured arm of
**one** strategy. The roll is a hash of the run id, so the same turn always rolls the same. Exploration has these
limits:

- the arm must have fewer than 32 turns;
- it goes only towards more work: route deep, best-of-N after a turn that would have none, an extra agent let
  through, or plan first on a turn that would work directly;
- harness goes both ways, because an auto lean turn keeps its verification level;
- tree search is never explored.

**Never explored:**

- a turn the user marked important: an effort they chose ("Think harder"), a harness, best-of-N, tree search or several
  approaches asked by the request, plan mode (the "Plan first" switch or an approved plan), a regenerated answer, a
  resumed turn, fast mode. Such a turn keeps every baseline and every extra agent;
- a replay or scripted run (SG-4, this lab's gate and A/B), a turn with a deadline (the coding bench) or an automated
  turn. The measured choices still apply there, so the A/B of `lab.strategy_selector` measures them;
- an arm without a paired A/B that kept it, or whose A/B was rejected (`ab/*.json`: the newest verdict of
  `agent.best_of_n`, `agent.tree_search`, `agent.harness`, `agent.plan_gate` or `lab.strategy_force.<dimension>` for
  that arm). Such an arm is never picked either. A rejected `lab.strategy_selector` turns the selector off;
- anything while the last release gate (`gates.jsonl`) lost a conquered case. The measured picks revert to their
  baselines then too.

The plan is a `strategy_selector` decision of the run and its part, with the evidence. A refused extra agent is one
more decision.

**Cost.**

- Off: a coding turn reads two settings (`lab.strategy_selector`, `lab.strategy_force`) and marks its arms (a dict in
  the run). No module is loaded at start-up.
- On: the plan takes one thread hop to read the entries and the lab's files. The lab's files are read at most once a
  minute.

## Repository understanding from your own fixes (LAB-4)

`lab.learned_localization: false`. The code is in `engine/coding/analysis/localization/fix_records.py` and
`learned.py`. Every verified fix of a coding turn teaches CarlEgid where things really are in that project.

**Recorded always, also with the switch off.** At the end of a coding turn whose entry in `data/solution_costs.json` is
`accepted` (a change whose last test run passed: verified by code), one record is added to
`<data>/lab/<user>/repo_understanding/<project>.json`:

| Part | What |
|---|---|
| `files` | the existing non-test code files the fix changed (paths relative to the project root), each with the symbols its changed lines fall in (the innermost function, method or class, from the turn's restore point; `symbols_known: false` without it). A file the turn created is left out: no ranking can find it |
| `ranking` | the files the localization showed, its pool of candidates with each one's score per signal kind (`s`: frame, path_mention, definition, callee, index_caller, spectrum...) and the factor of a file the request protects (`f`), the symbols it picked |
| `links` | constraints and decisions linked to those files and symbols: a file the request says not to change, the turn's root-cause / abandoned / plan lines that name a file or symbol of the fix, the failing tests the fix made pass |
| `set` | `development` or `unseen` (EV-9's sets): one fix in four, by a hash of the project and the run, is held out and never used to learn |

A record stops counting for good when its ledger entry is amended (regenerated, undone) or reopened (EV-7); an unknown
outcome after delivery changes nothing, a thumbs up never makes a fix verified. A temporary chat's turn records nothing.
The newest 300 fixes per project are kept.

**Per user and per project.** The folder is the user's (`guest` without an account); the project is a hash of the
repository's first commit (the same project after its folder is renamed, on any branch), else of its resolved folder.
Nothing is ever read across users.

**Refreshed by revision and working-tree hash.** The paths of the records are valid for the commit and the working-tree
hash (git status with each changed file's size and time) of their last refresh. When either differs, git's rename
detection from that commit to the working tree (plus a moved file git was not told about: same content) maps every
path of every record; a file missing on this branch stays (`present: false`) and is found again on the branch that has
it; each symbol's presence and line are read again.

**Measured: recall@k on the held-out fixes.** `python scripts/eval/repo_understanding.py [--user ID] [--json]` (read
only) prints per project the share of a fix's files that the ranking put in its first 1, 3 and 5, averaged over the
held-out fixes, with n (none: unknown, never zero): `shown` (what the turn showed), `baseline` (today's weights on the
recorded signals), `learned` (the weights fitted on the development fixes only, plus how many earlier development fixes
changed each file); and the symbols picked against the symbols changed.

**The switch (OFF).** On, a coding turn's localization scores its candidates again with the project's learned weights
(a deterministic coordinate search over 0, 0.5, 1, 2 per signal kind, kept only when the development fixes rank
better) and history, only files it already found. Only when the project's own held-out fixes say so: at least 5
development and 3 held-out verified fixes, the learned ranking no worse at any k and better at one; otherwise, and always
off, the ranking is byte-identical to before. The A/B: `scripts/eval/lab_ab.py --switch lab.learned_localization`;
both arms read a copy of the user's records (their own turns write to the copy).

**Cost.** Off: each ranking also keeps its per-signal scores (no measurable time: 2.5-2.7 ms per ranking either way).
At the end of an accepted coding turn, off the event loop: about 50 ms on this repository (7,900 Python files: git
status, two diffs, the symbols of the changed files). On: about 50 ms more before the localization.

## In the interface

The **Model Arena** page has an **Evaluation lab** section (`interface/js/components/model_arena_lab.js`, owner only),
which shows:

- the headline number, with its change and the runs as bars;
- the last gate, with **Run the gate now**;
- the offers;
- the conquered cases (deterministic, or needing a live run) with their set (an unseen case by its id only);
- the A/B verdicts, with why a run was not decided;
- the idle runs' switch, read only and off.

## Routes (owner only)

| Method | Path | Answer |
|---|---|---|
| GET | `/api/lab` | `{metric {headline, series}, ledger, sets, offers, gate, gate_running, ab, idle, problems}` |
| POST | `/api/lab/gate` | the gate's report (the gate runs check_lab_gate.py in a child process, one at a time per user) |
| POST | `/api/lab/offers/{replay}/pin` | `{expect, set}` returns the cases, as `GET /api/replay/cases` does |
| DELETE | `/api/lab/offers/{replay}` | `{dismissed}` |

## Files

Everything is under `<data>/lab/<user>/`, and `<user>` is `guest` without an account. Each file is plain JSON or JSON
Lines, is included in backups, and every object has `"format": 1`.

| File | Contents |
|---|---|
| `gates.jsonl` | the gate reports |
| `ab/<id>.json` | the A/B verdicts (the newest 100 are kept) |
| `ab/plans/<id>.json` | their pre-registrations (the newest 100 are kept; a folder of its own, so a previous version never lists them as verdicts) |
| `idle.jsonl` | `{night, started_at, step, outcome: done \| stopped_chat \| stopped_pause \| stopped_budget, seconds, exit_code}` |
| `runs.jsonl` | one line per seeded run of a task case in an A/B (`lab_ab.py`): `{source, case_id, set, seed, arm, model, live, verified, workflow, seconds, tokens, exposure, steps}` (no steps for an unseen case); the verified runs the reasoning layer learns from (RSN-8/9, RSN-DATA: `engine/agents/reasoning/experience/sources.py`) |
| `distilled.json` | RSN-9: the runs the idle distillation already read (`scripts/eval/reasoning_distill.py`, off) |
| `dismissed.json` | the dismissed offers |
| `cases/` | your own scripted cases |
| `repo_understanding/<project>.json` | LAB-4: the verified fixes of one project, its refresh state and the cached measurement (`{format, project, state, records, fitted}`) |
