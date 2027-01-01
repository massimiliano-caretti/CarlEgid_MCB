# Test writing on a 9B: why every arm lost v2/13, v2/14 and v2/20, and one lever (2026-12-22)

Source material, read only: the night trial ca0-new3arm-r1 (`~/CarlEgid_staging/ca0-new3arm-r1/work`). The CarlEgid
runs are `bench/runs/20261220_021543` (v2/13, v2/20) and `20261220_041718` (v2/14). The minimal loop's runs are
`work_minimal/20261220_024657` and `20261220_040719`, and OpenHands' are under `openhands/projects/<task>`. The tasks
are `bench/suite_v2/{13,14,20}` (task.yaml, repo, hidden mutants and tests). Background:
`docs/research/2026-12-22-beat-openhands-study.md` section 1 and `docs/research/2026-12-21-ca0-new3arm-forensics.md`.
Model: qwen3.5:9b, about 30 tok/s of decode, 300 s cap per task.

How these tasks are graded (`scripts/bench/coding_bench_grading.py`, `grade_mutation`):

- v2/13 and v2/14 are graded by mutation. The agent's tests must pass on the original code and kill at least 80 % of
  the hidden mutants (10 each).
- v2/20 is a feature with tests: hidden tests check once / off / unsubscribe and changes made during an emit.

## 1. Per-task diagnosis (CarlEgid arm, step by step)

### v2/13 write_tests_ledger (Python, pytest): ran early, then could not repair in time

| time | what happened |
|---|---|
| 0-8 s | read `wallet/ledger.py` and `tests/test_smoke.py` |
| 8-162 s | **one write_file of the whole suite**: 535 lines, about 45 tests, **4,622 output tokens, 153 s of decode** |
| 162 s | first run: **11 failed**, 34 passed |
| 162-293 s | one test fixed per step (10-20 s each); a context-growth reload at call 12 (24.5k tokens of prefill) |
| 293 s (cap) | 7 failed, 39 passed: the check fails (the tests must pass on the original) |

- **Every one of the 11 failures was a wrong expected value**, guessed instead of read from the code:
  - a withdrawal with no deposit first;
  - a balance that did not cover the 1 % fee (`InsufficientFunds('a: needs 5050.64 ...')`);
  - a transfer to an account never opened (`ValueError('unknown account b')`);
  - a history length that forgot the fee entry.
- The import and the runner were right. pytest showed the values, so the model knew what was wrong. It ran out of
  time fixing 11 guesses one by one.
- The automatic verification note made it worse. CarlEgid classified the 11 failing new tests as
  *acceptance pending* and told the model "Keep them as they are ... do not weaken their expectations to match the
  current code", the opposite of the request. This note is still in the code today: `findings.acceptance_pending`,
  chosen by `classification.new_test_finding` whenever no source changed.
- Other arms:
  - the minimal loop had 11 failures of the same kind;
  - OpenHands wrote 7,460 completion tokens and failed at the cap.

### v2/14 write_tests_js_validators (JavaScript, node:test): wrong assertion library and wrong values, with values hidden

| time | what happened |
|---|---|
| 0-11 s | read; the turn also got the debugging protocol, the reproduction-first note and the acceptance note (fixed since in bf34eaf87 and `behaviour_kept`) |
| 11-111 s | **one write_file**: 365 lines, **3,401 output tokens, 100 s of decode** |
| 111 s | first run: **8 failed**, 17 passed |
| 111-294 s | a 1,831-token multi_edit, two context-growth reloads (19k prefill at call 8) |
| 294 s (cap) | 2 still failing (one `propertyVal`, the multi-error value): the check fails |

- 5 of the 8 failures were `assert.propertyVal is not a function`. That is chai's API, used on `node:assert`.
- The other 3 were wrong expected values:
  - `validatePassword('abc')` returns 3 errors, not 1;
  - an age at the limit is "not realistic";
  - an IDN e-mail is "not valid".
- **run_tests hid the values.** `summarize_output` kept only lines with Error / assert / expected / actual. Node's
  TAP block reached the model as `name: 'AssertionError'` with no expected value, no actual value and no line. The
  model had to read its own test file again to guess what was wrong.
- Other arms:
  - the minimal loop failed at 119 s;
  - OpenHands wrote 8,892 completion tokens and failed at the cap.

### v2/20 js_emitter_once_off (feature with tests): values hidden, so the model rewrote its tests and not the code

| time | what happened |
|---|---|
| 2nd step | test file written (1,434 tokens, by 48 s); first run 10 failures, no values shown (`Store is not defined`, `emitter.once is not a function` did not appear either) |
| next steps | the emitter rewritten, wrongly: no snapshot during emit, `off` compared the wrapped function, once listeners never removed |
| call 8 | 6 failures, each shown only as `name: 'AssertionError'` |
| 132-215 s | **the model rewrote its TEST file (2,589 tokens)** instead of the code; a context growth; the cap hit in flight |

- The hidden failures were once/listenerCount, off of a once listener, and changes during emit.
- Other arms:
  - OpenHands produced only 305 completion tokens (a slow window), so it cannot be judged here;
  - the minimal loop failed at 212 s.

### The three, in one line each

| task | too long to write? | wrong runner / import? | wrong expected values? | values shown on failure? | could fix in time? |
|---|---|---|---|---|---|
| v2/13 | yes: 153 s before the first run | no | **11 / 45** | yes (pytest) | no: 7 left at the cap |
| v2/14 | yes: 100 s | **chai API on node:assert (5)** | **3** | **no** | no: 2 left |
| v2/20 | no (48 s) | `Store` not imported | n/a (a feature) | **no** | no: rewrote the tests |

Three general causes, none specific to these tasks:

1. **Guessed expected values** for code that already exists.
2. **One long write** (2-2.5 minutes at 30 tok/s) before the first feedback, plus API slips such as chai on
   node:assert or a missing import.
3. **Failure output without values** (node's TAP).

On top of these, a verification note told the model to keep the wrong tests.

## 2. The lever: evidence-first test writing (`agent.test_evidence`, OFF)

The lever lives in `engine/coding/assist/test_evidence/` (10 files, all under 600 lines). The setting is
off | auto (small models) | on, plus `agent.test_evidence_max_s` (8 s). It makes **no model call** and does all its
work deterministically before step 1. It also changes run_tests' text for TAP output only, under the same setting.

1. **The observed-behaviour table.** It applies only when the request says the tests must pass on the current code.
   - `api.py` reads the named Python / JavaScript modules without importing them. In Python it uses `ast`. In
     JavaScript it uses a scanner over the source with strings, comments and regex literals blanked; a template's
     `${...}` stays as code. It finds:
     - the public functions and classes, with their parameters, defaults, destructured options and the keys read
       from a parameter;
     - every comparison of a parameter, its length or its decimal places with a constant, with the constant resolved.
   - `values.py` and `plan.py` generate inputs:
     - both sides of every boundary (C-u, C, C+u and one half-way sample);
     - palettes by parameter name (e-mail, password, URL, ...) and length edges;
     - identifiers `'a'`, `'b'` and an unknown `'zz'`;
     - a parameter compared with a number is a number.
     
     Classes get a prepared object (identifiers opened, a small and a rich amount deposited), and every method row
     starts from a fresh object.
   - `py_harness.py` (stdlib only, `python -I`) and `js_harness.py` (Node, ESM via import, CommonJS via
     createRequire) call each case under a per-call timeout. They record the value returned or the error raised
     (type and message), the attribute diffs (`history += [...]`) and what the identifier queries read before and
     after (`balance('a'): 100 -> 0`).
   - The run goes through the chat's sandbox: `probes.runner.execution.sandbox_executor`, purpose "tests", network
     off, the project read-only, only the job folder writable. The job folder is removed afterwards.
   - `card.py` prints one line per call in the test's own syntax (`Decimal('1000.01')` in Python, `"a".repeat(243)`
     in JS). It keeps the normal call, both sides of every change of outcome, up to two calls per kind of
     error / value, and every length edge. It is capped at 5,500 characters.
2. **The kit** (`kit.py`), for every test-writing request:
   - the runner, read from the project's files (pytest, node:test, jest, vitest, go, cargo; mocha and ava get no kit);
   - the test file;
   - the runner's assertions (node:assert has no propertyVal / include / lengthOf / expect);
   - the exact import line;
   - batches of at most 8 short tests, run at once and then extended;
   - for pins-current requests, "when one fails, the test is wrong; take the value the run or the table shows".
3. **Legible node failures** (`failures.py`). In run_tests, node / npm TAP output goes through the per-test TAP
   parser (`frameworks.parse.parse_tap`, the one the evidence record already used). Each failing test keeps:
   - its location, as the assertion's line from the stack and not only the test's first line;
   - the message;
   - expected;
   - actual;
   - the operator.
   
   Go and cargo already worked this way. The output format (`TestSummary`, `format_summary`) and the tool schema are
   unchanged. This is not the stopped item #11: nothing is computed or suggested, node's own fields are just no
   longer dropped.
4. **The pinned request's verdict.** When the table says the tests pin the current code,
   `classification.new_test_finding` reports a failing new test as *not yet green*. Its advice is "the current code
   is the reference: change the test to the value the run shows, never the code", in place of *acceptance pending*
   ("do not weaken their expectations"). `acceptance.evidence_pins` also reads the request with its line breaks
   joined. The default `behaviour_kept` misses m08's "The tests\n must pass ...", and that default path is left as
   it is.

**Why it is general:**

- Nothing names a task, a file or a message. The inputs come from the code's own comparisons and parameter names.
- The harness exists for Python and JavaScript (ESM and CommonJS). The kit covers six runners, and the failure
  parser covers any TAP producer.
- It works for any request that asks for tests: write, add, create or extend, in English, Italian, French, Spanish,
  German or Portuguese.
- The table is built only when the current code is the reference (the TESTS_PASS_ON_CURRENT phrases). A feature
  request (v2/20) gets the kit and the legible failures but no table of the old behaviour, which is about to change.

**Cost on the 9B:**

- 0 model calls.
- About 0.1-0.3 s of sandboxed run.
- One note of 450-1,450 prompt tokens for the table plus about 300 for the kit. At the trial's prefill speed that is
  well under 2 s of prompt reading, against 100-153 s spent writing the files and more than 130 s repairing guesses.

## 3. Offline measures (`scripts/bench/test_evidence_replay.py`, no model call)

### 3.1 Would tests copying the table reach the grading's 0.8 kill ratio? Hidden mutants told apart

The same calls are made on each hidden mutant (`observe(same_calls=...)`). "Shown" counts the mutants that change at
least one line the note shows; "all rows" counts those that change any recorded row.

| task | pins current | calls | seconds | note tokens | kit tokens | shown | all rows |
|---|---|---|---|---|---|---|---|
| v2/13 write_tests_ledger | yes | 116 | 0.1-0.2 | 1,445 | 266 | **10/10** | 10/10 |
| v2/14 write_tests_js_validators | yes | 39 | 0.1-0.3 | 929 | 328 | **10/10** | 10/10 |
| micro m08 write_tests_password | yes | 28 | 0.1 | 452 | 265 | **8/8** | 8/8 |

Every line the table shows gives the input, the value and the outcome. A test that copies those lines kills every
hidden mutant of the three tasks.

Honesty notes:

- v2/13 and v2/14 were read to design the lever (tuning).
- m08 was meant as a check: with the design frozen it scored **2/8**. Two general bugs caused it:
  - the palette strings were cut away by the length samples;
  - an optional parameter with a literal default was never passed.
  
  After those were fixed it scored 8/8, so m08 is no longer a clean check.
- Later, the unit tests exposed three more general bugs, and these were fixed too:
  - `kind_of` read "account" as a count and "user" as a flag;
  - identifiers with a length limit got no length samples;
  - a JS template's `${...}` was blanked.
  
  The three tasks stayed at 10/10, 10/10 and 8/8.

### 3.2 An independent measure: CarlEgid's own mutation operators over every bench module (`--general`)

The lever was never tuned on this. The operators are `engine/coding/verification/mutation`, `python_mutants` and
`js_mutants` on every line, at most 25 per module. They run on all 61 Python / JavaScript source modules of
`bench/suite_v2` and `bench/suite_micro` that the harness could call, test-writing or not.

- **682 mutants: 402 (59 %) change a shown line**, and 403 change any row. The card loses almost nothing against
  the full harness output.
- Equivalent mutants cannot be told apart by any test, so 100 % is out of reach.
- The weak modules are the ones whose inputs the generator cannot build: dates (`planner/recurrence.py` 0/25,
  `planner/agenda.py` 0/8), objects of other classes as arguments (`crm/customer.py` 0/10, `sensors/report.py` 0/7),
  and I/O. Strong ones:
  - the three test-writing modules (25/25, 25/25, 21/25);
  - `tracker/sessions.py` 24/24;
  - `utils.py` 22/25;
  - `backup_tool/cli.py` 25/25.
- Takeaway: on plain-value APIs the table pins nearly all behaviour. Date and object inputs are the next step if this
  lever is adopted (section 5).

### 3.3 What the recorded arms spent (`--traces`)

| task | calls | seconds | test-file write | its decode | written by | failed at first run | output tokens after it |
|---|---|---|---|---|---|---|---|
| v2/13 | 14 | 292.6 | 4,622 tok | 152.9 s | 161.9 s | 11 | 2,425 |
| v2/14 | 12 | 293.9 | 3,401 tok | 99.7 s | 111.4 s | 8 | 3,240 |
| v2/20 | 10 | 211.1 | 1,434 tok | 38.8 s | 47.8 s | 10 | 4,152 |

On v2/13 and v2/14, 49 % of the cap went into the first write.

With batches of 8, the first run comes after about 800-1,100 tokens: 27-37 s instead of 100-153 s (the
trial's 100-140 tokens per test, times 8). The tokens written over the whole task do not shrink by themselves. What shrinks
is the number of guesses still wrong when the run comes back, and the repair tokens after it: 2,425 / 3,240 / 4,152
here, all spent on failures that the table would have shown or that legible failures would have explained.

### 3.4 Legible failures on the recorded states (re-run of the trace's own test files)

The edits of the trace were replayed onto a copy of the task repository, `node --test` was run, and both summaries
were printed.

- **v2/14, first run** (old summary 1,140 characters, new one 1,753). Old: five TypeErrors and three bare
  `name: 'AssertionError'` lines. New:
  - `validatePassword ... at test/validate.test.mjs:71`, with expected `['password must be at least 8 characters']`
    and actual `[... , 'password needs an uppercase letter', 'password needs a digit']`;
  - the five propertyVal failures grouped under one `assert.propertyVal is not a function` at line 182;
  - `validateAge ... :290`, actual `['age is not realistic']`;
  - the IDN e-mail, actual `['email is not valid']`.
  
  All three wrong values are now in the tool result.
- **v2/20, state at call 7** (600 → 871 characters). Old: six `name: 'AssertionError'` / `ReferenceError` lines.
  New:
  - `at test/emitter.test.mjs:15 ... expected: false actual: true`;
  - `:102 ... expected: true actual: false`;
  - `Store is not defined` at line 140, the missing import the kit's import line would have avoided.

## 4. The OFF switch and the plan

- **Setting.** `agent.test_evidence: "off"` and `agent.test_evidence_max_s: 8` are in
  `engine/core/settings/agent_coding.py` and `config/settings.yaml`.
- **Status.** `eval/off_status.yaml` gives "waiting for its GPU run". The screens trial does not judge it
  (`scripts/trials/screens_code.py`).
- **Plan.** `eval/plans/ca0-testwrite.yaml` is the rematch plus `agent.test_evidence="auto"`; the rematch's CarlEgid
  arm is its "off". It is **NOT launched**. It takes 3.2 h of caps and 4.3 h at the very most, and it runs only on
  the owner's word.
  - The three tasks it is for are in the rematch's tuning set.
  - The 7 clean tasks hold no test-writing task, so the plan can show at most that nothing else got worse there.
  - Clean evidence on test writing needs held-out test-writing tasks, which the bench does not have yet.
- **Reproduce.** See the `ca0-testwrite` row in `eval/REPRODUCE.md`:
  `python scripts/bench/test_evidence_replay.py --general --traces RUN1 RUN2 --task v2/20_js_emitter_once_off`.
- **Tests.** `tests/unit/coding/assist/test_evidence/` (31 tests) and
  `tests/tooling/test_bench_honest.py::test_the_testwrite_plan_is_the_rematch_plus_one_setting`.

## 5. Limits and what is left

- The table covers only Python and JavaScript. Go, Rust and Java test writing gets the kit only, with no observed
  values.
- Inputs are plain values. Dates, objects of other classes, files and the network are not generated (see 3.2), so
  modules built on them get thin tables.
- Legible failures need TAP. Node 22, used in the bench, prints TAP when not on a TTY. On Node 23 and later the
  default reporter is `spec`, and the change then does nothing; the old summary stays.
- With pytest the values were already visible (junit), so on Python the gain comes from the table and the kit alone.
- Bug left as it was, because the default path is on and outside this switch: `acceptance.behaviour_kept` does not
  see "The tests\n must pass on the current code" when it is split over lines (m08). With the setting on,
  `evidence_pins` covers it.
- Contradiction left as it was by default: a test-writing turn whose new tests fail gets *acceptance pending*,
  "do not weaken their expectations". With the setting on, the pinned case gets the opposite, correct advice.

## Held-out check (2026-12-22, evening): the design does not generalise yet

After the lever was committed (25dfbdc10, frozen), a separate set of 8 test-writing tasks was written without reading
the lever or this note (bench/heldout/code_unseen_tw8, frozen, set hash in its README). The witness replay was run
once on it, plus u10 of code_unseen16 (`scripts/bench/test_evidence_replay.py --bench <dir with the two sets>`):

| task | language | calls made | hidden mutants told apart (shown) |
|---|---|---|---|
| w01 parking fees (datetimes) | Python | 8 | 2/10 |
| w02 tool loans (Catalog of Tool objects, Italian) | Python | 0 | 0/12 |
| w03 league table | Python | 0 | 0/11 |
| w04 thermostat program (request broken over lines) | Python | 0 | 0/12 |
| w05 seat holds | Python | 0 | 0/11 |
| w06 colour helpers | JS ESM | 26 | 3/11 |
| w07 kanban board (Card class) | JS CommonJS | 29 | 2/12 |
| w08 dispatch workdays | JS ESM | 32 | 6/12 |
| u10 shipping rates | Python | 22 | 0/11 |

13 of 91 on the new set (14%), 13 of 102 with u10, against 28 of 28 on the tasks the design was read on (v2/13,
v2/14, m08). Four Python tasks got no call at all: their entry points take objects of other classes, datetimes or
parsed text the input generator does not build. Where calls were made, the lines shown rarely sit on the boundaries
the mutants move (grace periods, inclusive ends, off-by-one limits).

Consequences:

- `agent.test_evidence` stays OFF. The offline promise of the earlier sections holds only on the tuning tasks.
- The kit, the batching and the legible node failures do not depend on the input generator. They are not measured by
  this table.
- The next version is tuned ONLY on the general measure (`--general`, CarlEgid's own mutation operators over the
  bench's suite_* modules) and on new development tasks, never on code_unseen_tw8. code_unseen_tw8 is measured once
  more, after the next version is frozen, and that number is reported whatever it is.

## Version 2 (general inputs)

What changed in `engine/coding/assist/test_evidence/` (still OFF, no model call, no tool schema change, the same
sandbox path and per-call timeouts). Arguments and shown lines are now read from the code itself:

- **Objects of the project's own classes**: from the constructor signature, type hints, defaults, dataclass and
  NamedTuple fields, classmethod/static factories and module functions that return the class, in the module or in
  a module it imports (Python imports and relative JS imports, with or without the `.js`/`.mjs`/`.cjs` extension).
  `fee(Tariff(hourly=Decimal('2.50')), entered, left)`, `add(new Card("abc"), "doing")`.
- **Dates, datetimes, times, durations**: from hints, names and what the code compares and adds. Samples sit one
  unit step before, on and after every duration the code compares against (a 15-minute grace period gives 10:14,
  10:15, 10:16), and on both sides of compared hours and weekdays (a 14:00 cut-off gives 13:59, 14:00, 15:00).
  The harness then walks between two samples with different outcomes and adds the calls on both sides of the change.
- **Parsed texts**: the format is derived from `split` separators, anchored regular expressions, `int()`/`float()`
  conversions and `strptime` formats, with a valid text, its edges and a malformed one (`"2-1"`, `"2-"`, `"x-1"`).
- **Stateful objects**: the object is prepared by its building methods; the same call is then made again and again
  on one object until it is refused or changes nothing (`P2.add(new Card("abc"), "doing") called 4 times on that
  one object: 2; 3; 4; throws BoardError: WIP limit of 3 reached in doing | then canAdd("doing"): true -> false`).
  Queries also take the literals the code accepts (`canAdd("doing")`).
- **Choices**: the members of a module collection named like the parameter (`column` and `DEFAULT_COLUMNS`) or
  looked up by it (`this.columns.indexOf(to)`, `rates[kind]`). A parameter passed on to a module function (such as
  `_validate("radius", radius)`) gets that function's boundaries and choices.
- **Boundaries on both sides**: x-1, x, x+1 for numbers, and the same for dates. In the note, lines on a boundary,
  on an outcome change and on an error path are ranked first, and the targets share the 5,500-character budget in
  turn. Long repeated arguments get short names (`t1 = Tariff(...)`).
- **Plainer cases**: keyword-only parameters are passed by keyword (`Parcel(weight_kg=..., length_cm=...)`).
  Constructors that check their arguments are called on their own, including through a validator they call. So
  are records with computed defaults and errors that build their own message. A `Point = tuple[float, float]`
  alias is read as the tuple. Unit-suffixed names (`weight_kg`, `width_cm`) are numbers. A monorepo package is
  imported from its own folder, its sibling packages too. A target that cannot be prepared no longer stops the
  others.

Measures. **The held-out set (bench/heldout/) was not used: it was not opened, listed, run or measured at any point
while version 2 was written and tuned.** All numbers below come from `--general`, the default witness table over
bench/suite_*, and the new development fixtures.

`--general` (CarlEgid's own mutation operators, at most 25 mutants per module, every Python and JavaScript module of
the suite_* repositories; a module with no call counts all its mutants as missed):

| group | modules | version 1 (32742d388) | version 2 | modules with no call (v1 -> v2) |
|---|---|---|---|---|
| suite_micro | 8 | 51/83 (61%) | 68/83 (82%) | 1 -> 0 |
| suite_v2 | 67 | 351/771 (46%) | 566/771 (73%) | 13 -> 1 |
| total | 75 | 402/854 (47%) | 634/854 (74%) | 14 -> 1 |

Largest module gains: planner/recurrence.py 0 -> 23/25, backup_tool/core.py 0 -> 11/11, the three shapes modules
0 -> 38/73, geo_core distance.py 0 -> 18/21, planner/dates.py 3 -> 13/13, library/loans.py 4 -> 14/25,
invoicing/models.py 0 -> 10/12, src/pricing.js 7 -> 19/23. One module lost a mutant: m07 warehouse/stock.py
14 -> 13/14. A method whose name says it removes (`remove`) no longer prepares the object, so a line that showed it
is gone. The module still without a call is pricing_svc/settings.py: it has constants only.

Witness table on the suite tasks (hidden mutants, shown lines): m08 8/8, v2/13 10/10, v2/14 10/10. That is 28/28,
unchanged.

Development fixtures (tests/fixtures/test_evidence_dev, written for this work by a separate agent that had not seen
the lever's code or bench/heldout; 12 mutants each, kept as `tests/unit/coding/assist/test_evidence/
test_dev_fixtures.py`, which fails if a fixture loses a mutant):

| fixture | kind | version 1 | version 2 |
|---|---|---|---|
| parking_fees | Python, datetimes, a tariff dataclass | 1/12 | 6/12 |
| library_lending | Python, objects from a sibling module, due dates | 0/12 | 4/12 |
| league_results | Python, parsed score lines | 1/12 | 7/12 |
| seat_holds | Python, stateful holds with expiry | 0/12 | 5/12 |
| parcel_pricing | Python, keyword-only constructor, brackets (Italian prompt) | 2/12 | 8/12 |
| js_ship_dates | JS ESM, cut-off hour, business days | 1/12 | 9/12 |
| js_kanban_board | JS CommonJS, Card objects, WIP limits | 0/12 | 8/12 |
| js_hex_colors | JS ESM, parsed colours, clamps | 7/12 | 8/12 |
| total | | 12/96 | 55/96 |

A caveat on these fixtures: their topics were chosen from the kinds of code named in the held-out table above
(parking fees, seat holds, a league table, a kanban board, colour helpers, shipping). Only those titles were used;
the held-out code was never seen. Still, the topic overlap may make the held-out number somewhat better than on
code of other kinds.

No caches in the code read: the Python harness runs with `-B` and `sys.dont_write_bytecode` (`-I` alone ignores
PYTHONDONTWRITEBYTECODE), and the replay script sets both for itself and its subprocesses. A replay used to leave
`__pycache__` folders inside the bench repos it read. A unit test now replays a Python and a JavaScript fixture on a
copy and finds no `__pycache__`, `.pytest_cache` or `node_modules` in it.

Time: at most 0.18 s per observe on the largest fixture (seat_holds, 191 calls). The turn's limit
(`agent.test_evidence_max_s`) is 8 s. The note stays within 5,500 characters.

What is still missed, as seen on the fixtures and on `--general` (no held-out data): limits that need several
different objects (four seats for one person), behaviour that only shows in a sequence of different methods (lend,
then renew, then return late), mutants in money rounding modes and in tie-break orders that the normal samples do
not reach, and Callable parameters (no function is generated). The held-out set is measured once, by someone
else, now that version 2 is frozen.

## Held-out check of version 2 (2026-12-22, night, measured once)

Version 2 (general inputs, dc9af1e49) was frozen before this run and the held-out code was never opened while it was
written. Caveat: its development fixtures share their TOPICS with the titles in the table above (parking fees, seat
holds, league table, kanban, colour helpers, shipping), so this number may flatter the lever on other kinds of code.
Same command as before, run once, no cache written into the sets.

| task | calls before -> v2 | hidden mutants told apart (shown) before -> v2 |
|---|---|---|
| w01 parking fees | 8 -> 30 | 2/10 -> 7/10 |
| w02 tool loans | 0 -> 165 | 0/12 -> 1/12 |
| w03 league table | 0 -> 39 | 0/11 -> 4/11 |
| w04 thermostat program | 0 -> 19 | 0/12 -> 0/12 |
| w05 seat holds | 0 -> 76 | 0/11 -> 3/11 |
| w06 colour helpers | 26 -> 42 | 3/11 -> 4/11 |
| w07 kanban board | 29 -> 51 | 2/12 -> 12/12 |
| w08 dispatch workdays | 32 -> 54 | 6/12 -> 6/12 |
| u10 shipping rates | 22 -> 34 | 0/11 -> 8/11 |

37 of 91 on the new set (41%, was 14%), 45 of 102 with u10 (44%, was 13%). Every task now gets calls, but only one
task (w07) reaches the 0.8 kill ratio the grading asks for. What is still missed: limits that need several objects,
behaviour across several methods in a row, calendar rules (weekends, holidays), rounding and tie-break orders.
`agent.test_evidence` stays OFF; the set is now spent for tuning and the next version needs a fresh held-out set.
