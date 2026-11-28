# Blueprints

A blueprint is the structured intent of one feature, kept in the project next to the code and checked by programs.
It exists so that a coding agent — and the person reviewing its work — can tell at any moment what was asked, what
is built, what is proved, and what moved since. Code: `engine/coding/blueprint/`. Command line:
`python -m engine.coding.blueprint`.

## Why this shape

Writing long prose documents before coding has three known costs: the documents take longer to review than the code,
small models do not follow them reliably, and they fall out of step with the code the day after. A blueprint answers
each one:

- **Short structured fields instead of prose.** A need is one sentence, a priority and scenarios
  (given / when / then); a measure carries a number. Each part has a strict JSON schema, so a small model can fill it
  one part at a time with constrained output, and nobody has to read pages.
- **Programs check, not opinions.** The audit is rules only: no model call, the same findings in the same order for
  the same input, under a millisecond for a 50-need blueprint.
- **Done means proved.** A need is settled only when every one of its proofs — executable tests bound to it by
  name — passes. Nothing is ticked by hand.
- **The code keeps it honest.** Code and tests name the need they serve (`# need: N-03`); the trace finds them, and
  a settled need whose code, proofs or wording changed is reported as drifted.

## Files in a project

```
.carlegid/charter.yaml                 the project's principles
.carlegid/blueprints/<slug>.yaml       one blueprint per feature
.carlegid/cache/                       trace and facts indexes (rebuilt at will)
tests/blueprints/test_bp_<slug>.py     the proofs (generated as failing skeletons)
```

## A blueprint

```yaml
slug: export-pdf
title: Export the report as PDF
intent: The person sends reports to clients who cannot open our format.
needs:
  - id: N-01
    text: The person exports the open report as a PDF file
    priority: 1                      # 1 = the smallest useful delivery
    scenarios:
      - given: an open report
        when: the person chooses "Export as PDF"
        then: a file is written whose first bytes are the PDF signature
    measures:
      - {what: export time of a 20-page report, target: "< 2 s"}
steps:
  - {id: S-01, does: render pages to PDF, serves: [N-01], files: [src/export.py]}
  - {id: S-02, does: add the menu entry, serves: [N-01], after: [S-01], files: [src/menu.py]}
questions:                           # at most three; each with the answer taken if nobody replies
  - {ask: "A4 or Letter?", choices: [A4, Letter], suggested: A4, answer: A4}
assumptions:
  - one page size per report
settled: {}                          # written by `prove`, never by hand
```

Steps never say which of them may run side by side: that follows from `after`. Steps with no order between them
form one wave; two of them touching the same file are reported, so the clash is settled by ordering them before
anyone starts.

## The charter

```yaml
rules:
  - {id: no-raw-http, kind: no_import, module: requests, where: "src/**", says: "HTTP goes through our client"}
  - {id: no-build-output, kind: no_path, where: "dist/**"}
  - {id: small-files, kind: line_cap, limit: 600, where: "**/*.py"}
  - {id: every-need-proved, kind: proof_per_need}
  - {id: lint-clean, kind: command, run: "ruff check .", timeout_s: 120}
  - {id: plain-names, kind: prose, says: "names say what a thing is, not how it is built"}
```

Every rule a program can check is checked; prose rules are only handed to whoever works on the project. Command
rules run only on request (`audit --run-commands`), since they may be slow.

## Commands

| Command | What it does |
|---|---|
| `draft "<title>"` | a new empty blueprint (never over an existing one) |
| `audit <slug>` | the consistency report; exit 2 on a blocking finding, 1 on a high one |
| `trace [<slug>]` | each need's code and proofs, orphan tags, drift |
| `proofs <slug>` | a failing test skeleton for every scenario that has no proof yet |
| `prove <slug> [--need N-01]` | run the proofs; settle the needs whose proofs all pass |
| `status` | every blueprint: needs settled, findings by severity |
| `facts [--budget N]` | what already exists in the project, for a prompt (facts, never needs) |
| `schema <part>` | a part's JSON schema (for constrained model output) |

All take `--json` and `--project <folder>`.

## What the audit checks

- ids: shape (`N-01`, `S-01`) and uniqueness
- needs: a sentence; at least one scenario, each with its outcome; a step serving it; a proof (with the trace; high
  when the charter asks one per need); measures with a number; the same need twice; vague wording in English and
  Italian ("robust", "veloce", "etc.", "TODO", "???"); at least one need of priority 1
- steps: a need served, existing needs and steps only, no waiting on itself, files named
- questions: at most three, none still open (an open question blocks the work), each with a suggested answer
- graph: no cycle; parallel steps never touching the same file
- trace: drift of settled needs; tags naming no need; unqualified tags when a project has several blueprints
  (`# need: export-pdf/N-01` names the owner)
- charter: every executable rule

Severities, from the worst: `stop`, `high`, `medium`, `low`.

## Measured (2026-11-06, this repository: 5,276 source files)

| Operation | Time |
|---|---|
| audit, 50 needs and 50 steps | 0.8 ms |
| trace, cold | 0.28 s (1.5 s before the literal-search scan) |
| trace, warm (per-file cache) | 49 ms |
| facts, cold | 1.5 s (6.2 s before parsing in parallel) |
| facts, warm | 52 ms |

## In the agent

Off (`agent.blueprints: false`) until the paired benchmark of phase C shows it helps; with it off, a coding turn is
exactly as before. On, once per coding turn before the first step (`engine/agents/modes/blueprint_turn.py`):

1. **Size** (`engine/coding/blueprint/sizing.py`), from the turn's difficulty features and effort, deterministic:
   - `direct`: fast effort, a short follow-up, a question, a traceback, or a request under 40 words with at most one
     file and one step, no large or wide change, and not 25+ words with the complex-task words. Nothing is drafted:
     the acceptance-first note already asks for its one acceptance test.
   - `full`: a large or wide change, 4+ enumerated steps, 3+ files named, or 120+ words at deep / heavy effort.
   - `light`: everything else. An active blueprint grows (light to full), never shrinks.
2. **Draft** (`drafting.py`), by the turn's model with the parts' JSON schemas as the constrained output format:
   `light` = 1 call (needs, at most three questions, assumptions), `full` = 2 calls (+ the steps). Short fixed system
   prompts (the model's cache keeps them); the request, the existing facts (`facts.render`: reuse, never a need) and
   the charter's principles in the user message. Code mends what rules can (ids renumbered, unknown references
   dropped, questions cut to three with a suggested answer); then the audit, and ONE repair call at most, only for
   the stop / high findings a model can mend.
3. **Questions** (`asking.py`) go through the turn's clarification path: the Intent Contract gets them as unknowns
   with "ask", the note says to ask them as multiple choice with the suggested answer and stop; the next message is
   their answer (a choice named or numbered, "ok" = the suggestions). Nobody to ask (autonomous turn, "never ask", a
   question already asked for the task): each takes its suggested answer as a visible assumption.
4. **Proofs first**: the failing skeletons are written before any implementation (only when the turn may write the
   project).
5. **Brief** (`brief.py`): the note carries only the slice of work: the needs still open or drifted, the steps that
   serve them and every step after them (the re-plan touches only that subgraph), the first wave of those steps,
   their files, the charter rules for those files, the tag to write, and the parallel hint (`delegate_parallel`, one
   task per step, each owning its own files) when the wave has several steps. A blocked blueprint gets the reasons,
   never work.
6. **End of turn** (`work.at_end`, from the verification's turn-end gate): trace and drift read again, the open
   needs' proofs run in one pytest process, each need settled or left open; still failing proofs send the model back
   once. The findings (audit, drift, needs not settled) become evidence rows of the review, no model call.

The chat's blueprint is remembered in `.carlegid/cache/active.json`; a delivered blueprint (every need settled) gives
way to a new one for the next new request.

Cost measured with schema-valid replies: light 1 call, about 950 tokens with a 2.5 KB facts block; full 2 calls,
about 1,800 tokens; at most one more call for a repair. Code around the calls: about 1 ms. The note: about 450
characters for a three-step wave.

## Measuring it

Blueprints stay off (`agent.blueprints: false`) until a paired benchmark says otherwise. The plan was written before
any run: `eval/plans/blueprints-ab.yaml` (arms, sample, statistics, decision rule). The arm is chosen per turn by the
request's `blueprints` field (`true` / `false`, `blueprint_turn.enabled`), so both arms run on the same engine,
commit and settings; each blueprint turn records a `blueprint` decision in its run (size, side calls, estimated
tokens) that the benchmark row keeps.

With CarlEgid running and the machine otherwise idle:

    # a smoke of the setup first: 2 tasks x 1 repetition, both arms (about 1-1.5 hours)
    python scripts/bench/blueprints_ab.py run --model qwen3-coder:30b --task 01 --task 07 --repetitions 1
    # the real run: 32 tasks x 3 repetitions x 2 arms = 192 runs, interleaved, resumable
    python scripts/bench/blueprints_ab.py run --model qwen3-coder:30b
    # the report and the decision (Markdown; --out FILE.md, --json FILE)
    python scripts/bench/blueprints_ab.py report

Expected duration: the v2 tasks' time budgets add up to 41,700 s per pass (mean 1,303 s a task) and the recorded v2
runs took a median of 1,200 s, so 192 runs take about 55-70 hours plus any thermal pause: about three days of an
otherwise idle machine. Stop it at any moment (Ctrl+C) and run the same command again: finished blocks are kept, an
infrastructure failure is retried once. Before each block the CPU package temperature is read; at 92 °C or more the
run waits until it is below 80 °C. `run --list` prints the pending blocks; `run --fake --results FILE` is a dry run
with synthetic rows (no engine, no model) through the whole pipeline.

The report (`scripts/bench/blueprints_ab_report.py`) gives, overall and per blueprint size (direct / light / full):
pass rates with Wilson intervals, the exact McNemar test on the paired runs and the exact sign test on the per-task
majority, the bootstrap interval of the pass difference, median wall time and tokens with the Wilcoxon signed-rank
test and a bootstrap interval of the median difference, violations, mutants killed and review lines. Decision ON
only when B is non-inferior (low end of the pass difference above -0.05), better on at least one of pass rate,
violations or mutants killed, and within 1.3x the wall time and 1.5x the tokens of A; otherwise OFF with the failed
clauses named. A size that wins on its own can be switched on alone.
