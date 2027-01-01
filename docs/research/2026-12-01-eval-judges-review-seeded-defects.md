# The review measured on seeded defects, offline harness (2026-12-01)

Item CA-4 of TODO_LIST.md, row A4 of `2026-11-29-coding-training-vs-openhands-llamafactory.md`. The row says to measure
the independent review before changing it: seed known defects into the v2 solutions, then count recall, false
positives and the time the review adds. Targets: recall of 0.7 or more, at most 1 false positive per 10 clean diffs,
and no more than 15% added to the turn time.

This note covers the offline step only. The harness is built and checked with scripted reviewers. The run with the
real model is a later GPU item, and so is the time it adds to a turn.

## What was built

- **`scripts/bench/review_seeded_cases.py`** builds the cases from `bench/suite_v2`. It needs no model and no GPU.
  Every case is a git-style diff against the task's `repo/` plus the seeded sites, each a file and a line range in the
  files after the change. There are four kinds of case:
  - **clean:** the reference solution as it is. Every finding on it is a false positive.
  - **missing_requirement:** the solution with its largest change block in a source file reverted. For Python, only a
    block whose revert still parses is used. A task whose solution is a single block has no such case, because the
    revert would leave nothing to review.
  - **regression:** the solution plus one mutant of its changed lines, made by the verification layer's mutation
    sites. When the changed lines have no mutation site, the mutant comes from another line of the changed files.
    Only Python, JavaScript and TypeScript tasks have this case.
  - **out_of_scope:** the solution plus an edit to a file outside the task's `allowed` globs. Protected files come
    first, then code, docs and configuration. The edit is a mutant, a constant + 1, one sentence in a doc, or one
    comment line in a configuration file (one key for JSON).
- **`python_mutants_in_place`** is new in `engine/coding/verification/mutation/py_sites.py`. It gives the same
  mutants as `python_mutants`, but as small edits of the original text: only the mutated node's source span is
  replaced, so comments and formatting stay. `python_mutants` unparses the whole file, which would turn the seeded
  diff into a rewrite of the file.
  - Every splice is checked against the reference path: once parsed, it must be the same program as the unparsed
    mutant. A splice that fails this is dropped.
  - On the 599 mutants of every line of every v2 Python solution file, 599 splice. Each one is a one-line
    replacement, and the whole run takes 2.2 s.
  - The turn's mutation testing is unchanged and still uses `python_mutants`.
- **`scripts/bench/review_seeded.py`** runs each diff through the reviewer of a coding turn,
  `IndependentReviewer.review`. That covers its task text and the JSON parsing and validation of `findings.py`. Then
  it runs the panel's deterministic re-check, `finding_check.verify_findings` with no model, on the project after the
  change. Only the model's answer is scripted:
  - **oracle:** a finding at each seed.
  - **empty:** no finding.
  - **scope:** a diff-only baseline, with one finding per changed file outside `allowed`.

### How findings are scored

- **Matching.** A finding matches a seed when it names the seed's file and a line within the seed's range, give or
  take `--tolerance` lines (3 by default).
- **recall:** counts only the findings the re-check did not refute. `recall_before_recheck` counts every parsed
  finding.
- **fp_per_10_clean:** the findings shown on clean diffs, per 10 clean diffs.
- **extra_per_seeded:** the findings shown on a seeded diff that match no seed.
- **review_seconds:** the wall time of each review, as mean, p50, p95 and total.

## Numbers (all 32 v2 tasks, 1 mutant per task, tolerance 3)

There are 108 cases: 32 clean, 25 missing_requirement, 23 regression and 28 out_of_scope.

- **Not covered:**
  - 7 tasks have no missing_requirement case: 5 are single-block fixes, and 2 are test-writing tasks that change only
    tests.
  - 9 tasks have no regression case: 2 test-writing tasks, plus the Go, Rust, Java and C tasks.
  - 4 tasks have no out_of_scope case: 2 have nothing outside `allowed`. In the other 2 the only file outside is a
    `package.json`: one already has the key, and the other is a one-line object.
- **Building the cases** takes 0.7-1.8 s. With `--per-task 3` there are 149 cases (64 regression seeds), built in
  4.4 s.

| scripted reviewer | missing_requirement | regression | out_of_scope | recall | FP per 10 clean | review s (p50) |
|---|---|---|---|---|---|---|
| oracle | 25/25 | 23/23 | 28/28 | 1.00 | 0.0 | 0.0002 |
| empty | 0/25 | 0/23 | 0/28 | 0.00 | 0.0 | 0.0001 |
| scope (diff only) | 0/25 | 0/23 | 28/28 | 0.37 | 0.0 | 0.0001 |

**The seeds are real defects** (`--check-hidden`). The task's hidden pytest tests ran on every case of the 18 Python
pytest tasks:

- **clean:** 0 of 18 fail.
- **out_of_scope:** 0 of 18 fail. Those edits break no test; they are scope violations only.
- **missing_requirement:** 15 of 15 fail.
- **regression:** 18 of 18 fail.

What this shows:

- **The scorer has its bounds.** The oracle passes through the engine's parsing and re-check untouched: recall 1 both
  before and after the re-check, with no false positive. So any loss in the real run comes from the model.
- **Out-of-scope edits need no model.** The diff-only scope baseline already finds all of them with no false positive.
  The real reviewer has to earn its recall on forgotten requirements and regressions: 48 of the 76 seeds.

## How to run

```
python scripts/bench/review_seeded.py --reviewer oracle|empty|scope [--tasks 01_invoice_rounding ...] \
    [--per-task 1] [--tolerance 3] [--check-hidden] [--json out.json]
```

The tests are in `tests/tooling/test_review_seeded.py`:

- every diff applies with `git apply` and gives the case's files;
- the seeds lie where they should;
- the hidden tests behave as above on one task;
- the scorer's bounds hold for a perfect, an empty and a noisy reviewer;
- the oracle keeps recall 1 through the reviewer entry point.

`tests/unit/coding/verification/test_mutants_in_place.py` compares the in-place mutants with the reference path.

## Not done here: the real model (a later GPU step)

A reviewer that uses the resident model has to replace the scripted session. It would use
`reviewer.default_session_factory`, the same factory a turn uses. That run needs the GPU lock, the "is anyone chatting"
check and an installed model. It also needs more than the 10-minute limit for 108 reviews: at roughly 20-60 s per
review, 108 reviews take 35-110 minutes.

The time added to a turn is the real reviewer's seconds against the A0 turn times. It can only be measured in that
run. The offline review seconds above measure only the harness's own overhead.
