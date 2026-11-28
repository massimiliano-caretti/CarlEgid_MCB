# I205 restructure — runbook for the real run on main

The rehearsal (branch of the I205 worktree, 2026-10-11, on main 3ca687c9) ran every step below on a copy of main and proved it:
1 964 files moved, 1 944 files rewritten, 20 modules split, every engine module imports, ruff clean, the model-facing
snapshot identical (566 tool schemas, 44 agents, both orchestrator prompts), the fast test subset and the full
suite compared with main. The real run repeats the same commands on main. Mechanical part: about 10 minutes;
with the checks and the review of the reports: under 1 hour. The full suite (1-5 hours, depending on the load) is
step 9 and can run afterwards / overnight.

Rules: nobody else edits the repository during steps 1-8 (D97); never start CarlEgid or a model during the run;
one pytest process at a time.

```bash
cd ~/PYTHON\ CODE/CarlEgid_MCB
PY=~/miniforge3/envs/chatbot_llm/bin/python
REHEARSAL=<the rehearsal branch>            # holds the tooling
mkdir -p /tmp/i205
```

## 0. Start (2 min)

```bash
git status --short                                   # must be empty (commit or stash first)
git checkout main
git tag pre-I205                                     # the rollback point
git checkout -b restructure-I205
git checkout $REHEARSAL -- scripts/dev/restructure/*.py scripts/dev/restructure/*.md tests/test_structure.py
git commit -m "I205 restructure tooling"
TOOLING=$(git rev-parse HEAD)
$PY scripts/dev/restructure/verify.py snapshot --out /tmp/i205/snap_before.json      # model-facing texts, 20 s
$PY -m pytest --collect-only -q -p no:cacheprovider tests | tail -1                  # note the count N
```

(Do NOT bring the rehearsal's `move.lock.tsv`: `plan` writes the lock of THIS tree.)

## 1. Plan (30 s)

```bash
$PY scripts/dev/restructure/restructure.py plan
```

Must end with `0 problem(s)`. Otherwise:
* `UNMAPPED engine/<new package>/...` — a package or file added to main after the rehearsal: add a rule to
  `move_map.py` (a domain agent: a `Domain(...)` entry; a format package: `PACKAGE_MOVES`; a loose file:
  `FILE_MOVES`), commit, run `plan` again;
* `PLANNED SOURCE MISSING` — a file the map names was renamed or removed on main: update the entry;
* `COLLISION` / `TARGET EXISTS` — two files would land on one path: rename one target in the map.

## 2. Move, shims, rewrite, fixups (1-2 min, 4 commits)

```bash
$PY scripts/dev/restructure/restructure.py run
```

It runs `clean-caches` (bytecode-only folders), `plan`, `move` (git mv), `shims` (`engine/main.py`,
`engine/launch.py`), `rewrite` (imports, patch targets, module strings, paths, anchors, documents) and `fixups`,
committing after each. Read its output:
* `FIXUP NOT APPLIED <file>` — main changed that code: open `fixups.py`, apply the same edit by hand, commit;
* `NOTE <file>:<line>: import shares its line` — rewrite that import by hand;
* `NOTE ... anchor ... -> ...` — `Path(__file__)` anchors recomputed (read the list; the tests cover them);
* `PROSE LEFT UNCHANGED` — prose that names a moved path (tool result notes, examples in tool descriptions,
  playbooks): on purpose unchanged (the model must see the same bytes); fix them later in a separate, reviewed
  commit (they are listed in the rehearsal report too).

## 3. Structure ratchet (10 s, 1 commit)

```bash
$PY tests/test_structure.py --init
git add tests/support/structure_allowlist.json && git commit -m "Structure (I205): structure ratchet allow-list"
```

## 4. Splits (2-3 min, one commit per split)

```bash
$PY scripts/dev/restructure/split_module.py split-all
```

A split that fails is rolled back and the run stops: `BLOCKING ...` (a patched name bound locally, a `global` of
another part) or `a cycle` (the part -> part edges are printed): move the named names to another part in
`splits.py`, commit, run `split-all` again (finished splits are skipped). See SPLITS.md for the documented
(manual) splits that come after I205.

## 5. Verification kit (3 min)

```bash
$PY scripts/dev/restructure/verify.py all --base $TOOLING --snapshot-before /tmp/i205/snap_before.json
$PY -m pytest --collect-only -q -p no:cacheprovider tests | tail -1     # N + 5 (tests/test_structure.py)
```

`all` = compile, AST duplicate definitions, ruff, a fresh-interpreter import of every engine module, every
function / class of $TOOLING still present with the same AST size, `node --check` of the touched JS, the
snapshot comparison (only renamed module lists may differ), and the fast pytest subset (structure, i18n,
tool_policies, network_route_inventory, framework_domain_agents, domain_routing_corpus, delegation, agent_eval,
prefix stability / turn prefix extension, I128 layering, on-demand). Known failure on main itself:
`test_agent_eval.py::test_offline_run_has_no_failure_and_runs_the_tools` (presence-here-now, time dependent).

## 6. Owner checks (5 min)

```bash
bash -n scripts/launch/start_carlegid.sh scripts/launch/stop_carlegid.sh
$PY -c "import engine.main, engine.launch, engine.app.main; print('entry points ok')"
$PY -m engine.launch status                          # the shim runs the launcher (CarlEgid stays stopped)
node --test integrations/vscode-carlegid/test
```

## 7. Merge

```bash
git checkout main && git merge --no-ff restructure-I205
```

## 8. Live smoke (owner rule)

Restart CarlEgid, `scripts/release/smoke_live.py`, scan the logs, stop CarlEgid and unload the models. Logger names of
moved modules changed (e.g. `engine.tools.sandbox` -> `engine.sandbox.core`): a log filter on an old name must be
updated (none in config/ in the rehearsal).

## 9. Full suite (about 5 h on a shared machine; one pytest process at a time)

```bash
git clone -q --shared . /tmp/i205/after && git -C /tmp/i205/after checkout -q restructure-I205
$PY scripts/dev/restructure/run_suite.py run --root /tmp/i205/after --out /tmp/i205/after.json
# the "before" run: the same on a clone at pre-I205 (or reuse a recent one)
$PY scripts/dev/restructure/run_suite.py compare /tmp/i205/before.json /tmp/i205/after.json \
    --lock scripts/dev/restructure/move.lock.tsv
```

Each test file runs alone with a 900 s timeout (the jedi tests can hang); `compare` matches moved test files
through the lock and prints the cases that passed before and do not pass now (parametrize ids that named a moved
module are recognised as renamed). Rehearsal result: 11 794 passed before, 11 797 after (+5 structure tests, -2
renamed ids); the only difference left is `test_spss_run_with_pspp`, which also fails on main when rerun (PSPP
message wrapping, flaky).

## Branches created before the restructure

Replay the restructure on the branch, then merge: both sides then have the same layout and the conflicts are only
real content conflicts.

```bash
git checkout <branch>
git merge pre-I205                                   # the branch is current with main as it was before I205
git checkout restructure-I205 -- scripts/dev/restructure/*.py tests/test_structure.py
git commit -m "I205 tooling"
$PY scripts/dev/restructure/restructure.py run       # the branch's new files are mapped by the package rules
$PY tests/test_structure.py --init && git add tests/support/structure_allowlist.json && git commit -m allowlist
$PY scripts/dev/restructure/split_module.py split-all
git merge main                                       # the restructured main
```

Conflicts to expect: `scripts/dev/restructure/move.lock.tsv` and `tests/support/structure_allowlist.json` (take
main's: `git checkout --theirs <file>`, then `$PY tests/test_structure.py --shrink`), and real conflicts where the
branch and main changed the same lines. A small branch (a few commits) can instead be cherry-picked onto the
restructured main: `git cherry-pick -X find-renames=40 <commits>` (edits of moved files follow the renames), then
the files the branch ADDED still use old import paths: `restructure.py rewrite --only $(git diff --name-only
--diff-filter=A restructure-I205..HEAD)`, a new file in an old folder is moved by hand (`git mv`) to its new
folder, then `verify.py imports`, `verify.py ruff` and the branch's tests. (Run `rewrite --only` on files that were
never rewritten: the `Path(__file__)` anchors are computed from the old location.) A new domain agent on a branch: put it in
`engine/domains/<family>/<name>/` (agent.py, playbook.md, tools.py) and its tests in
`tests/unit/domains/<family>/<name>/`; `tests/test_structure.py` checks it.

## Rollback

* Before the merge: `git checkout main && git branch -D restructure-I205` (main untouched).
* After the merge, nothing else committed: `git reset --hard pre-I205` on main (owner's consent: it drops commits).
* After the merge, other commits on top: `git revert -m 1 <merge commit>` (one commit); work committed after the
  merge uses the new paths and must be ported back by hand.
* Nothing in data/, settings keys, API routes, tool names or prompts changes, so the installed CarlEgid runs the
  old code again after a restart; `python -m engine.main` / `engine.launch` work in both directions (shims).

## Alias shims (only where outside code needs them)

| Shim | Why |
|---|---|
| `engine/main.py` -> `engine.app.main` | `python -m engine.main` in start / stop scripts, autostart entries, launch.py's process match |
| `engine/launch.py` -> `engine.app.launch` | `python -m engine.launch` (README, desktop entries, the user's habit) |

Every other old module path is rewritten everywhere in the repository; there is no other shim. Old shims that
already existed are moved with their packages and still work (`engine/integrations/telegram_bridge.py`,
`engine/formats/scientific_files/{alignments,features,sequences,singlecell,structures,variants}.py`); deleting them
needs the owner's consent (plan phase Z).
