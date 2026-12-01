# Pre-registered experiment plans

One YAML file per experiment of TODO.md's LAUNCH PLAN, written and committed BEFORE its run (rule R1). The schema
and its check: engine/maintenance/evaluation/plans.py (CI fails on an invalid plan). A number changed after the data
were seen is a new plan with a new id and fixed_at, never an edit: every result stores the plan's digest
(engine/maintenance/evaluation/ledger.py), so an edited plan no longer matches its results.

Public result summaries (numbers only) go to eval/results/<plan>/<run>.json; docs/CLAIMS.md links to them.

Every plan has its row in eval/REPRODUCE.md (how to rerun it; tests/tooling/test_reproduce_commands.py fails on a
plan without one). scripts/release/eval_package.py freezes the plans, the sets and the scripts of one commit into
the evaluation package, with each plan's digest in its MANIFEST.json.
