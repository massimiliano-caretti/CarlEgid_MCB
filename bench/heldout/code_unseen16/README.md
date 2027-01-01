# CODE-UNSEEN: the frozen held-out coding set (16 tasks)

The honest scoreboard of "beat OpenHands at coding with the same local model": 16 tasks written on 2026-12-22,
frozen the same day, before any agent (CarlEgid, OpenHands, the minimal loop) ever ran on them.

**Rules (never broken):**

1. **Never opened while tuning.** No prompt, skill, rule, workflow example, harness change, fine-tuning example or
   step-by-step study may be derived from these folders. Tuning work reads bench/suite_v2, bench/suite_micro,
   eval/harness_ab and the like, never this folder. A run's transcripts on these tasks are not read to find fixes.
2. **Reported apart.** A result on this set is its own line (eval/plans/code-unseen16.yaml), never pooled with the v2
   tuning set.
3. **Frozen.** Every task folder's SHA256 (`coding_bench_tasks.folder_digest`) is pinned in the plan
   (`frozen.task_sha256`); tests/tooling/test_code_unseen.py fails if a task changes. A broken task is retired and
   replaced by a new one with a new id, never edited.
   One exception, 2027-01-01: a town's name in the sample rows of u01 and u16 was replaced by another of the same
   length, and their two pins renewed; the requests, the code and the checks are the same.
4. **Once seen, used up.** After a run is read (its failures studied), the set counts as seen: the next round needs a
   new frozen set (code-unseen-NN), and this one joins the development tasks.

Format: the v2 task format (bench/suite_v2/README.md): `task.yaml`, `repo/`, `hidden/`, `solution/`. Run with
`python scripts/bench/run_coding_bench.py --suite unseen ...` or, the comparison,
`python scripts/bench/coding_vs_openhands.py --plan code-unseen16 --dry-run`.

The mix: 12 Python and 4 JavaScript tasks (no Go or TypeScript: the OpenHands container has no `go` or `tsc`, and
this machine's Node has no TypeScript stripping, so neither arm could build and test them both); 5 easy, 7 medium,
4 hard for a 9B model in 300 s; bug fixes in multi-file projects, features, an API refactor that keeps behaviour, a
performance fix, a test-writing task graded by mutants, a red-CI task, CLI and configuration work, a monorepo, two
requests in Italian.
