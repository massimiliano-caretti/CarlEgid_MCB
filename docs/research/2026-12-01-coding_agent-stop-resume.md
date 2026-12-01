# Stop under load, crash + resume without repeated side effects (T40)

Date: 2026-12-01. Area: coding agent robustness. No model, no GPU: a scripted fake model drives the real `ChatRunner`.

## What was unproven

`tests/integration/robustness/test_restart_mid_turn.py` covered a stop or crash during one shell command. Two cases
were not tested:

1. a stop under load: several processes of several kinds at once, after which every process must end;
2. a crash after a commit, a push or a file write, then "Continue", without repeating any of them.

## Method

`tests/integration/robustness/test_stop_under_load.py`: two chats at once. Chat A starts a background process
(`shell_session start`), a Python session whose code starts a child process, then `delegate_parallel` with two coder
sub-agents (one in the project, one forced into an isolated worktree), each running a long `run_shell`. Chat B runs
an `arena` whose first attempt runs a long test command in its worktree. Every long command is a `sleep 86<n>.5`,
found on the host by its command line (`/proc`, pid namespaces included). Then:

- engine shutdown (`shutdown_services`, the lifespan's SIGTERM path), with the sandbox `task` (bubblewrap) and `off`;
- the user's Stop of both chats.

`tests/integration/robustness/test_resume_side_effects.py`: a project on a work branch with a local bare remote whose
`post-receive` hook counts the pushes. The first turn reads `app.py`, writes it, commits (`git_commit_changes`) and
pushes (`git_push`); the engine "crashes" after the write, after the commit, after the push, or in the middle of the
push (the remote took it, the hook holds the client). The old engine's database connection is closed (a dead engine
writes nothing more), a new engine starts on the same file, and "Continue" resumes. The resumed model is the worst
case: it repeats every action, exactly or spelled differently (`./app.py`, `git_push` without its branch). The test
user approves every dialog except the ones that warn the action was done or its outcome is unknown.

## Results

| Check | Before | After |
|---|---|---|
| Shutdown under load: processes left (5 sleepers + Python kernel) | 0 | 0 |
| Shutdown: worktrees left (isolated sub-agent, arena) | 0 | 0 |
| Shutdown: both turns journaled "interrupted" (shutdown), every tool call with one result | yes | yes |
| Shutdown: the coding turn's last action in the journal / resume note | `run_shell` (a sub-agent's call) | `delegate_parallel` |
| User Stop under load: the turns' commands end; the chat's background process and Python session stay | yes | yes |
| Resume, exact repeats (4 crash points): side effect repeated | never (asked, refused) | never |
| Resume, respelled repeats (`./app.py`, `git_push {}`): file rewritten silently | yes (mtime changed) | no (asked "already done") |
| Resume, respelled push: dialog warning | none | "already done" / "outcome unknown" |
| Remote commits / pushes after every resume | 1 / 1 | 1 / 1 |

Two defects found and fixed:

1. **A respelled side effect ran again.** The resume recognised only exact repeats (`action_signature`: tool name +
   arguments hash). A model writing `./app.py` instead of `app.py` rewrote the file without any dialog. Now every
   recorded side effect also carries an idempotency key (`task_store.action_key`): schema defaults filled, path
   arguments resolved to the absolute paths the call acts on, and a tool's own canonical form
   (`Tool.idempotency_arguments`: `git_push` names its remote and current branch, `run_shell` drops its time limit and
   keeps its resolved folder). A resumed call matching a key asks with the same warning as an exact repeat. Setting
   `agent.resume_equivalent_actions` (on; off = exact repeats only, as before). Entries keep their `signature`: a state
   written by this version is read by the previous one, and an older state without keys still works.
2. **The journal named a sub-agent's call as the turn's last action.** Sub-agents' `tool_call` events reach the
   turn's emit; the journal replaced the turn's own running call (`delegate_parallel`, `arena`) with the sub-agent's
   `run_shell`, and the resume note told the main model "your last action was run_shell". A call of another agent
   while the turn's own call still runs no longer replaces it (`turn_journal._nested_call`).

Also: `tool_finished` now receives a hidden tool too (it got only offered tools, so a hidden tool's side effect was
started durably but never recorded as done).

## Cost of the key (per side-effecting call, this machine)

| Tool | `action_signature` | `action_key` |
|---|---|---|
| write_file (2 KB content) | 14 us | 148 us |
| run_shell | 5 us | 61 us |
| git_commit_changes | 21 us | 97 us |
| git_push | 4 us | 327 us |

A first version of the `git_push` key ran `git symbolic-ref` and `git rev-parse` (32 ms, in the event loop, twice per
push); the branch is now read from the HEAD file (`git_push.head_branch`, linked worktrees included). Read-only calls
compute nothing; the key is taken twice per side-effecting call (start, end) and only with the setting on.

## Tests

- `tests/integration/robustness/test_stop_under_load.py` (3 tests, ~21 s)
- `tests/integration/robustness/test_resume_side_effects.py` (7 tests, ~9 s; the last keeps the "before" behaviour
  with the setting off)
- `tests/unit/agents/runs/test_action_key.py` (7 tests)
