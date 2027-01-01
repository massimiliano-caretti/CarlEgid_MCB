# Capabilities: what to ask and what happens

**The idea.** You write a request; the engine's agent loop chooses tools, asks your permission where a tool's policy
says `ask`, runs them, checks the result and answers. The same request works from the interface, `carlegid ask`, the
SDK or `/v1` with `model: "carlegid"`. Below, each area with a request to try and the parts of the code that serve it.

The examples need the models of the area to be installed (Settings > Health lists what is missing). Quality is not
claimed anywhere: what has been measured is in [docs/CLAIMS.md](../CLAIMS.md).

## Chat and agent

```text
Plan a three-day trip to Lisbon in March, check the weather averages, and give me a packing list.
```

The router ("Auto" model) sends simple conversation to a small model and multi-step work to a larger one
(`router` in `config/settings.yaml`). Complex tasks get a plan in the working memory, then execution with tools, then
a check of files and results before the answer. Writing while it works is taken in at the next safe point.
Specialists (`coder`, `researcher`, `documents`, `media`, `computer`, `email`) can run in parallel
(`delegate_task`, `delegate_parallel`). Code: `engine/agents/`.

## Coding agent

```bash
carlegid run --project ~/code/myapp "add a test for the parser and make it pass"
carlegid review --project ~/code/myapp          # the uncommitted changes reviewed, nothing changed
```

The project folder becomes the root of paths, searches and tests. Tools: `edit_file` / `multi_edit` (only what was
read can be edited), `search_code`, `find_files`, `file_outline`, `code_navigation`, `run_tests`, `shell_session`,
`undo_changes`. Commands and scripts run in a sandbox (bubblewrap, or a Podman / Docker container): writes only in the
project and the chat's folder, network off unless a command asks with a reason; optionally one container kept for
the whole session (`sandbox.session_container`, off by default: [configuration](configuration.md)). Inside, `/tmp`
and `/var/tmp` are the chat's own folders: what one command leaves there the next command of the same chat finds,
never the computer's `/tmp` nor another chat's (removed with the chat, the oldest entries dropped past a size cap).
The programs installed in your home folder that CarlEgid finds (also those linked into `~/.local/bin` from another
folder, and the folders of `tools.extra_program_dirs`) are on the commands' PATH, read-only; keys, keyrings, mail,
settings and caches stay hidden. Downloading a program by hand (`curl` / `wget` / `aria2c` of an archive, package or
installer, or `curl ... | sh`) is an install: it asks like `install_package`, every time. Every turn is a restore
point.
Benchmarks: `python scripts/bench/run_coding_bench.py` (results are local; none is claimed yet). Code:
`engine/coding/`, `engine/tools/code/`, `engine/sandbox/`.

### The environment of a green check

When the tests of a coding turn pass after its last change, CarlEgid writes down the environment that gave that
green: where the commands ran (bubblewrap, a container, the chat's session container, limits only, a remote SSH
folder), the container image and its id, the interpreter and its version, the package managers and the key packages,
a fingerprint of each lock file (`uv.lock`, `package-lock.json`, `Cargo.lock`...), the setup commands that ran
(`setup` of CarlEgid.md in the chat's worktree, the session container's own setup), the passing test commands and
the exact content of the files they ran on. It is kept with the proof of the turn (the delivery report and Run
details show it under "Proof") and with the project (`data/verification/environments/`, the last 20 per project;
never for a temporary chat). It is only a record: `agent.verification_environment_record` (on) turns it off.

**Run again in the same environment**, under the proof, runs the recorded test commands again, after you confirm, in
the same sandbox and nothing else (only the commands CarlEgid's own verification chose; their reports go to a fresh
folder in `data/verification/reruns/`). It is refused, with the reasons, when this computer no longer offers that
environment: another sandbox, a missing or re-pulled image, another interpreter, a changed lock file or changed
packages, a project folder that is gone. A check that ran on a remote folder is run again from its chat. If the
project's files changed since, the check still runs and says it checked the files as they are now. Code:
`engine/coding/verification/environment_record.py`, `environment_rerun.py`; the routes are
`/api/chat/{id}/environment-records/{record}` and `.../rerun` (owner only).

### A bug reproduced before the fix

A bug-fix turn already asks the agent to write a test that shows the bug before it changes the code, and the final
check proves new tests red on the old code and green on the new one. With `agent.bug_reproducer_first` (off by
default) two steps are added:

- **Before the first edit**, the Bug reproducer role (the callable role `bug-reproducer`) tries to reproduce the
  report and writes the failing regression test. Its word is not enough: CarlEgid runs that test itself on the
  current code, and only a failure for the reported reason (the reported error, or a failing assertion on the
  behaviour; not an import or setup error) makes it the turn's reproduction. The agent is then told to fix the code so
  that test passes. If the role could not reproduce the bug, the agent gets what was observed and the missing
  conditions, and is told never to claim a reproduction.
- **At delivery**, the same test runs on the old code (the files as they were before the turn, in an isolated copy)
  and on the new code. Under "Proof", the delivery report and Run details say which: it fails before and passes after;
  it still fails after; it passes on the old code too (not a reproduction); it fails before for another reason; or the
  bug depends on something not available here (missing data, another platform, timing, a service that cannot be
  reached), with the lines that show it and what was observed. A test kept outside the project (when you asked for
  no new test files) runs in the copies and is never written into the project.

Code: `engine/coding/verification/bug_reproduction.py`, `copy_runs.py`; the role is
`engine/agents/roles/builtin/bug-reproducer.md`.

### Targeted checks on complex changes

The final check runs the tests linked to the changed files. With `agent.targeted_checks` (off by default) CarlEgid
also checks what the patch can break elsewhere, chosen from the change itself:

- **Callers and contracts** (every change): the project files that import the changed code or call it (the import
  graphs, and the repository index when one exists). A public function, class or method removed, or no longer
  accepting the old calls (a parameter removed, renamed or moved, a new required one), is named; each caller is
  checked against the code as it was and as it is, so only the problems this change brought count (an unknown name,
  wrong arguments; for JavaScript and TypeScript an import of something no longer exported, and the errors of a
  language server already running). The callers' own tests run when the check did not run them already.
- **An API** (route, view, handler or controller files, route decorators): compatibility as above, and permissions:
  an endpoint that lost the permission check it had, or a new endpoint without the check its neighbours use.
- **A migration** (`migrations/`, `alembic/versions/`, `.sql`...): recovery, its way back (a `downgrade()` that does
  something, `reverse_code`, a down section or file); old data, the tests that go through the migration, and "not
  tried on old data" when there is none.
- **A refactor** (a request that asks for one, not a bug or a feature): preserved behaviour, the tests of the
  changed code and of its callers run on the old code and on the new one; a test that passed before and does not now
  is a changed behaviour.

Problems go back to the agent once, before it finishes; everything is shown under "Proof" in the delivery report.

**Existing tests edited** (`agent.tests_edited_notice`, on: it only reports): the delivery lists each test that
existed before the turn and was changed, with the changed test names and the reason in the agent's own words (the
sentence of its messages that names the file or the test), or "no reason given". With the targeted checks on, an
agent that did not say why is asked once, at the end of the turn. Weakened tests are still caught by the test-integrity
guard. Code: `engine/coding/verification/targeted_checks.py`, `contract_diff.py`, `tests_edited.py`.

### A frontend change shown in the browser

After a change of a web page, the app check already opens the app in a headless browser and reports uncaught
errors, console errors and failed requests. With `agent.frontend_qa` (off by default) the delivery also shows the
behaviour: one user path followed on the old code and on the new one.

- **The path.** Declared in `CarlEgid.md`, when the project wants a fixed one:

  ```yaml
  ---
  verification:
    app:
      qa_path:
        - click: "#clear-cart"
        - expect_text: "Cart is empty"
  ---
  ```

  Otherwise it is taken from the change (the app is opened, a new button or link is clicked, the new ids and texts
  must appear); when nothing can be taken from it (a style change), the Frontend QA role proposes the steps. Steps:
  `open` a path, `click` / `type` / `expect` a CSS selector, `press` a key, `expect_text`, `wait`.
- **Before and after.** The app of the code as it was (an isolated copy) and the app as it is now are each started in
  the sandbox and the path is followed in the browser: each step with its outcome, the console and JavaScript errors,
  and a screenshot. Under "Proof", the delivery report says whether the path works after the change (or at which step
  it fails) and shows the two screenshots.

It uses the Chrome or Chromium already installed (the one the app check uses); nothing is downloaded, and without a
browser it says it was not run. The time comes from the turn's verification budget. Code:
`engine/coding/verification/frontend_qa.py`, `app_check/user_path.py`; the role is
`engine/agents/roles/builtin/frontend-qa.md`.

### From an issue to a pull request and back from CI

With `gh` or `glab` logged in, a coding chat goes from an issue to a draft pull request and back from its CI:
`forge_issue` reads the issue, the turn makes the patch and its tests pass, `git_push` and `forge_pr action=create`
open the draft (a draft is the default). Every publishing step asks first, also with full access: the push, opening
the PR, a comment, marking it ready (`forge_pr action=ready`). Nothing is published by itself.

- **Evidence tied to the exact commit** (`integrations.forge.pr_evidence`, on): the PR description gets an
  "Evidence" section that names the commit and says whether the passing tests ran on exactly that commit (the
  recorded environment of the green check keeps the content of every file, compared with the commit), on the same
  files by time (no file of the commit changed after them), or not on it. `forge_pr action=evidence` posts it again as
  a comment for a new head, with the state of its CI.
- **Failures told apart, and a bounded fix loop** (`integrations.forge.ci_fix_loop`, off by default;
  `ci_fix_attempts`, 2, at most 5): when `forge_ci` finds failing checks, each one is compared with the same check on
  the base branch's commit (the local `<remote>/<base>`) and, for the tests CarlEgid ran itself, with the baseline
  taken before the first edit. A failure the base already had is named in the PR and left alone; one the change
  brought gets a targeted fix attempt (reproduce it with `run_tests`, change only what it needs, push again: asked).
  After the last attempt the loop stops and reports. With the loop off, the CI guidance stays the one of
  `max_ci_rounds`.

The CI card shows the commit the checks ran on and, with the loop on, where each failure comes from. Code:
`engine/integrations/forge/commit_evidence.py`, `ci_compare.py`, `engine/tools/git/forge.py`. The GitHub Action's
[issue-to-pr example](../../integrations/github-action/examples/issue-to-pr.yml) opens the draft from CI.

### Working on another computer (SSH)

A chat can work on a folder of another computer you reach over SSH: the interface and the model stay here, the
files and the commands are there. Allow the host first in `remote_workspace.hosts` (an `~/.ssh/config` name or
`user@host`); its key is always checked, and a host seen for the first time shows its fingerprint until you accept
exactly that one.

- In the browser: Code project > Remote folder (SSH), pick the host and type the folder.
- In the terminal: `carlegid chat --remote build-box:/home/me/project`, or `/remote build-box:/home/me/project` in a
  chat (`/remote off` comes back to this computer). `ask` and `run` take `--remote` too.
- In Zed and the other ACP editors: `carlegid acp --remote build-box:/home/me/project`.
- A name you use often: `remote_workspace.folders: {build: "build-box:/home/me/project"}`, then `--remote build`.

The file tools, `run_shell`, `run_tests` and `shell_session` act on that folder, under the chat's permission rules
(`remote_workspace.command_approval`). Commands run in the sandbox the other computer has, chosen like this one's
(`agent.sandbox*`): bubblewrap, then firejail, then Podman or Docker with the sandbox image already there. Only the
project folder is writable, the rest of the system read-only, your home hidden, the network off unless a command asks
for it and you agree. If none of these is there, the commands run without isolation (the secret variables removed),
and the tool card and Settings > Programming > Remote workspaces say so; with the sandbox set to containers, or with
the WEB button red and nothing that can cut the network, they are refused instead. CarlEgid never installs anything
on the other computer.

`shell_session` can also start long commands there in the background (a development server, a watcher), read their
output, list and stop them. They stop when you stop them, when the chat is deleted or moved, or when CarlEgid
stops; their output is kept in `~/.cache/carlegid/remote-jobs/` on the other computer only while they are listed.

### Projects run by several agents

A small request stays with one agent, in its chat. For a bigger goal you can ask for a project: the goal is split
into tasks with dependencies, each task goes to a role, and the project is followed from one view over sessions and
days.

```bash
carlegid project new "add a CSV export with tests" --folder ~/code/myapp --run   # the planner splits it
carlegid project new "fix issue 42" --folder ~/code/myapp --plan plan.yaml       # or your own plan
carlegid project list
carlegid project show 3f2a                    # tasks, budget used, evidence, decisions, the combined patch
carlegid project run 3f2a                     # run, or resume after a stop or a restart
carlegid project stop 3f2a [--task t2]        # the whole project, or one worker
carlegid project reopen 3f2a t3 --note "use the smaller fixture"
carlegid project reopen 3f2a t4 --rebase      # rebase and retry: t4 again, on top of the task it clashed with
carlegid project check 3f2a                   # the integration checks of the combined patch again
carlegid project apply 3f2a                   # shows the patch and asks before writing anything
```

- **Plan.** Without a plan, the first task is the `planner` role, whose answer adds the tasks. A plan you give is a
  list of tasks: `id`, `title`, `role`, `depends`, `files`, `tools`, `budget`, `success`, `side_effects`. A role is
  looked up by name in the agents of the @ menu; when it is absent the task uses the closest team role (explorer,
  implementer, tester, reviewer). The task's tools are only the ones the project allows (its permission ceiling);
  a read-only project refuses writing roles.
- **Each worker inside its perimeter.** A worker's tools are the ones your chat allows (a /skill or command with
  allowed-tools), the project's ceiling and its task's list allow AT ONCE; when they share none the worker has no
  tool at all (its brief says "Tools allowed: none" and why), never every tool. A call outside them is refused
  naming the rule that refused it. Writes: your chat's plan mode and a read-only project hold for every worker, and
  a task whose role only reads (planner, explorer, reviewer...) keeps no change it made (dropped and named in its
  evidence). Two more rules per project (`permissions.network` and `permissions.remote_model`, `--no-network` and
  `--local-only` on `carlegid project new`, two boxes in the board's form): no web tools for the workers (shell
  commands follow the sandbox's network rule, as always), and nothing of the project sent to a remote model: a task
  whose model is remote is blocked before it starts (never replanned), and any later remote request of its run (a
  cloud step) is refused by the remote gate, which names the rule.
- **Hand-offs.** Each role starts from a brief (goal, snapshot, files, tools, budget, success criteria and, kept
  short, what the earlier tasks found) and answers with a result (status, changes, evidence, blockers). A task is
  done only with evidence; without it, it waits for you. The decisions that changed the plan (the plan itself, a
  replan, a stop, a reopen) are in the project's log, with who and why.
- **Where the work happens.** With a code folder, each writing task works in its own git worktree that starts from
  the changes of the tasks before it; the tester's commands run there, outside the generation slot. The changes of
  the finished tasks are combined into one patch, in dependency order. The patch reaches your folder only with
  `project apply` (or Apply... on the board) and your confirmation, after a restore point. The patch is kept as long
  as the project exists (other Arena records still go after 14 days) and is removed with it.
- **The combined patch is checked as a whole.** A patch being available is not the same as a patch that works: when
  the run ends, the project's tests (the same `run_tests` machinery as a tester task, or the project's configured
  verification command) run on exactly the combined change, applied in a scratch worktree. The patch is then
  *verified* (tests passed, none failed, nothing timed out), *partial* (the only failures are ones the base has too),
  *failed* (a test fails that passes without the patch) or *not verified* (no tests, zero tests run, a timeout, the
  checks stopped or switched off). A reproduction a task recorded (the bug reproducer's regression test) is also run
  red on the base and green on the combination. Only a verified patch is applied on a plain confirmation; any other
  one shows **Apply unverified...** on the board, says so in its dialog, and in the terminal needs your answer or
  `--unverified` (`--yes` alone refuses). A patch prepared again into a different one loses its checks until they
  run again (**Run the checks again**, `carlegid project check`, `POST /api/projects/agents/{id}/checks`). Settings:
  `agent.project_patch_checks` (on; off = the diff only, always unverified) and `agent.project_patch_baseline` (off;
  on = the whole suite also on the base when the patch passes, so a test failing before and passing after counts as
  a reproduction; it doubles the time of the checks).
- **An honest outcome.** A finished project says what its recorded evidence supports, never more, on the board's
  card, in `carlegid project show` / `list`, in the terminal chat's and ACP's `/board`, in the project's log and in
  its JSON (`outcome`): *reproduced and fixed* only for a measured red -> green (a recorded reproduction failing on
  the base and passing on the combined change, or base failures the patch fixed); *plausible fix* when the checks
  passed but nothing reproduced the problem first; *pre-existing test failures* when the only failures are ones the
  base has too; *checks missing* for a timeout, zero tests, checks off or stale; *partial* when some tasks did not
  finish; *failed* for a new failure or a conflict. A timeout, zero tests or a reviewer's approval alone are never
  more than *checks missing* (the approval is listed as an opinion, not a measurement).
- **Checks bound to the files they ran on.** The checks of the combined patch keep a digest of each file they ran
  on. Read later (the board, `carlegid project show`, the project's JSON `proof`), they still hold while those
  files are there; after a rebase or a task run again (another patch), a base pinned again, or an applied file
  edited since (by hand, or part of the patch undone) they are marked as no longer holding, with the files that
  differ and the checks to run again. The same comparison works against a commit (the one of a pull request: did it
  keep exactly what was checked?). A coding turn's proof says the same when read after a diff accepted only in part
  or an edit: the run's `proof.rerun` lists the test commands and red -> green tests to run again.
- **Every task's work is kept.** Workers, reviewer and final patch are composed by the same rule and in the plan's
  order, so what a task saw is what is delivered: its changes to a file that an earlier task created are its own
  changes, and work built on an older version of a file is put back in line instead of overwriting the newer one. The
  checks belong to the exact content of the patch, not to its preview. A file that cannot be carried (binary, too
  large) is named.
- **The parts must fit together.** After the patch is combined, the Python files it changes and those that import them
  are read again: a call to a function that another task renamed, an argument that is gone, an import of a file that
  moved take *verified* away and are listed with their line, also when no test runs that line.
- **Every criterion gets an answer.** A task's "done when" list is numbered and its worker answers each one (met, not
  met, not checked). A "done" with a criterion not met is not done; one nobody answered is shown as such. A bug that
  a task reproduced must stop showing on the combined change. A task run again is told what already failed on it.
- **Your files are safe.** A patch is written whole or not at all: if a file cannot be written, or CarlEgid stops halfway,
  the files go back as they were (at the next start, too). If you changed one of the same files while the patch
  waited, your change is kept and merged when the lines differ (its checks then run again on the result); on the same
  lines nothing is written and you are told. With only part of a patch applied, the result is no longer called
  verified.
- **One fixed base.** When a project with a code folder is created, CarlEgid records the snapshot every worker and
  the checks start from: the folder's commit plus its local changes (modified, new and deleted files; ignored files
  are left out, and so are caches, links and files over the copy limit, named in the log), kept as a commit under
  `refs/carlegid/projects/<id>` without touching your branch, index, stash or files. A commit or a branch switch in
  the folder while the project runs changes nothing for its workers. The brief of each task names the commit and
  the local changes it includes; the board and `carlegid project show` show the base. Every base change is in the
  project's log: a "Rebase and retry" (the task now starts from the other task's changes too), or a base that
  vanished from the repository (pinned again from the folder, with the reason). A folder that is not a git
  repository is not pinned: the log says so, and says when the folder changed. Deleting the project removes its
  ref. Setting: `agent.project_fixed_base` (on; off = each worker copies the folder as it finds it).
- **Same files.** Two writing tasks whose declared files overlap (the rules of `file_ownership.py`: the same path, or
  a folder and a path inside it) and that do not depend on each other are put in order when the plan is made, by
  the planner or by you: the later one in plan order waits for the earlier one and works on top of its changes. The
  log says so ("t3 waits for t2", who: coordinator, with the files). If two tasks still change the same file (files
  not declared, or changed outside the declared set), the patch is not combined: the board lists the conflict with a
  **Rebase and retry** button, `project show` prints the command (`carlegid project reopen <id> <task> --rebase`),
  and the API has `POST /api/projects/agents/{id}/tasks/{task}/rebase`. Only the later task runs again, from the
  earlier one's changes; its old changes are dropped and the other tasks keep their results.
- **Concurrency and budget.** One model generation at a time by default (`agent.project_gpu_generations`); tests,
  file work and CPU work of other tasks go on beside it. How many tasks run at once follows the rule of
  `carlegid batch` (model slots, free RAM, free turn slots). The project has one budget (seconds, tokens, attempts);
  a task whose share is spent stops cleanly, and the board and `project show` say which budget ran out. Seconds are
  working seconds: the time a task waits for the generation slot or for a model to load is not counted, and is
  shown apart ("waited 42 s for the model (not counted)"). Tokens are every model call of the task's agent and of
  the sub-agents it starts, counted as they end, also when the task is stopped or runs out of time.
- **Stops and restarts.** The project, its tasks and the log are in the main database. After a stop or an engine
  restart, `run` resumes: finished tasks are never redone, an interrupted task without side effects starts again, and
  one that may have changed something outside its worktree waits for you (reopen it to run it again). A blocked task
  can be replanned: only its branch is replaced. Deleting an account stops its running tasks and removes its
  projects, their tasks, their log and their saved patches.
- **Where to see it.** The agents board (`/board`, or the Agents list) shows the projects above the live sessions:
  the tasks in four lanes (running, needs you, waiting, done) with role, files, budget used and evidence. In the
  terminal chat and in the ACP editors, `/agents-board [id]` shows the same project and task ids; `/board [id]` does
  the same unless the folder has its own command or skill named `board`, which then wins (yours is never hidden,
  and the projects stay at `/agents-board`). The browser chat and VS Code follow the same rule: `/agents-board`
  always opens the board, `/board` too unless the chat has its own `board`. API:
  `/api/projects/agents` (each account sees its own projects).

Code: `engine/agents/projects/`, `engine/api/routes/chat/agent_projects.py`, `integrations/cli/carlegid_cli/project.py`.

### The same delivery view in the browser, VS Code and the terminal

What a coding turn or a project's patch delivered is one state, served by the engine as `delivery` (in the Run view
`GET /api/runs/<chat>/run/<run>` and in a project's JSON), and every client draws the same lines from it: whether the
checks still hold for the files as they are now, why not, the files changed since, the **checks to run again** (the
test commands and the red -> green tests of a turn, the runs of a project's checks), a patch applied only in part,
and the restore point that undoes it. A session started in one client and resumed in another shows the same state
and the same evidence.

| | Browser | VS Code | Terminal |
|---|---|---|---|
| Open the files, see the diff | delivery report, Changes panel; the board's **Choose hunks…** | Run page (file → diff); **CarlEgid: Show a project run by several agents** (file, Diff) | `carlegid project show <id> --diff` / `--hunks` |
| Apply only some hunks | Changes panel (a turn); **Choose hunks…** (a project) | review view (a turn); the project tab's boxes and **Apply the chosen hunks…** | `carlegid project apply <id> --hunks ID,ID --unverified` |
| Run the checks again | **Run again in the same environment** (Run page); **Run the checks again** (board) | **Run the checks again** (Run page, project tab) | `carlegid delivery recheck`; `carlegid project check <id>` |
| Undo the whole delivery | **Undo the turn** (delivery report, Run page); **Undo…** (board) | **Undo this turn** (cards, Run page); **Undo…** (project tab) | `carlegid delivery undo`; `carlegid project undo <id>` |

```bash
carlegid delivery                  # the last turn of the terminal's last chat: files, checks to run again, undo
carlegid delivery --chat <id> --run <run> --json
carlegid delivery recheck --chat <id>   # the recorded tests again, same sandbox (asks first)
carlegid delivery undo --chat <id>      # the whole turn back from its restore point (asks first)
carlegid project show 3f2a --hunks      # each file's hunks with their ids
carlegid project apply 3f2a --hunks 1a2b3c4d,5e6f7a8b --unverified
carlegid project undo 3f2a              # the applied patch back from its restore point; the patch is ready again
```

- **Hunks of a project's patch.** They are the hunks of the review of a turn (the same ids). Every hunk of a
  verified patch is the verified apply; anything less is not what the checks ran on, so it is applied only as an
  unverified patch, with your explicit word (the dialog and the terminal say so), and its proof then names the files
  that differ and the checks to run again. A new or a deleted file is all or nothing.
- **Undo.** A turn goes back from its restore point as the chat's Undo does (later turns too). A project's applied
  patch goes back from the restore point made before it was written, and the patch is ready again: apply it again,
  whole or in part. Nothing is undone without a confirmation.

API: `GET /api/projects/agents/{id}/patch` (`files`: each file's hunks), `POST /api/projects/agents/{id}/apply`
(`hunks: {path: [ids]}`), `POST /api/projects/agents/{id}/undo` (`{confirm: true}`, the owner only). Code:
`engine/coding/verification/delivery_state.py`, `interface/js/utils/delivery_lines.js` (and its copy in the VS Code
extension), `integrations/cli/carlegid_cli/delivery.py`.

## Documents (RAG)

```bash
curl -X POST http://127.0.0.1:8780/api/knowledge/sources -H "Content-Type: application/json" -d '{"path": "~/papers"}'
```

```text
In my papers, which experiments used a learning rate above 1e-3? Cite the files.
```

Folders are indexed (PDF, Word, OpenDocument, slides with notes, spreadsheets, EPUB, e-mail, notebooks, code...) with
semantic (`bge-m3`) and text search; answers cite file and position and carry an evidence card (queries, excerpts,
ranks, sentences not backed by the documents). `read_document` reads one document in full within the context limit;
a per-chat "Documents only" switch keeps the answer to the documents. Scanned pages and images go through OCR
(`knowledge.ocr`: Tesseract, else the vision model); a PDF with a poor text layer is read again
(`knowledge.pdf_extractor`). Hard documents (tables, formulas, scans) can be read by Granite-Docling v2, off by
default: `knowledge.granite_docling: true` with the optional `carlegid_media` environment and its model
([INSTALL](../INSTALL.md#optional-the-media-environment-carlegid_media)). The chat model comes first on the GPU:
`knowledge.granite_docling_device: auto` starts it there only when its need (the CUDA budget
`knowledge.granite_docling_gpu_budget_mb`, 2500 by default, plus the CUDA context) is free beside the chat model's
planned footprint, never while a ComfyUI generation or a fine-tuning run holds the GPU (the CPU then). On the GPU its
memory is capped at the budget and given back after every page (a page beyond it is read by the usual path); a
generation, a chat model's load or a chat turn stops it first (never in the middle of a page), and it stops after
`knowledge.granite_docling_gpu_idle_s` unused (120 s). Code: `engine/knowledge/`.

Besides folders, a source can be a mailbox (Add mailbox: the chosen IMAP folders, read-only) or **cloud documents**
(Add cloud documents): a OneDrive or Google Drive folder, a SharePoint document library or a Confluence space,
copied into `data/knowledge_connectors/<id>/` and kept in sync at the interval chosen in the dialog (only the new and
changed files are downloaded, deleted ones leave the index). It uses the connector of that service, which must be on
with its sign-in or token (Settings > Connectors, [CONNECTORS](../CONNECTORS.md#synced-into-the-document-index-pc-45));
the limits are `knowledge.connector_max_file_mb` (15), `connector_max_sync_mb` (500) and `connector_max_items` (5000).
When a sync fails (a revoked sign-in, the service offline) the source keeps its index and says why.

### Collections shared with people and groups

Folders are grouped in **collections** (Home, Work, Papers...); a chat searches one of them, chosen at the top of the
chat. A collection can be shared, in Documents > a collection > Edit:

- with **people**, one by one: they search it and open its documents (read-only);
- with **groups** (the ones of Settings > Users and network > Groups, also those kept in step by the company sign-in):
  each group gets *No access*, *Can read* or *Can write*, and a badge says how many people that reaches. **Can
  read**: search it and open its documents. **Can write**: also rename it, edit its description and instructions,
  choose its folders among its owner's and update them (Documents > the collection > Folders). An **owning group**
  can be named too: its members may write, and it says who looks after the collection.

Deleting a collection, its left-out files and who it is shared with stay with its owner and the administrator.
Before a share opens the collection to more people, the sensitive-data check offers to leave out the files with
secrets, e-mail addresses, phone numbers, IBANs or tax codes; a left-out file stays hidden from everyone but its owner.
A change of someone's groups applies at once. A group's own limit on shared collections (the groups' "collections"
list) still applies: the badge counts the people it keeps out.

Citations follow the same rules as the search: an answer cites only files the asker may open, and the link of a
citation (`GET /api/knowledge/open`) never opens a file of a collection the asker does not reach, nor a left-out one.
The same holds for `search_documents`, `read_document`, `list_knowledge_sources` (also through `carlegid mcp-serve`),
the document inspector and the automatic document context. Routes: `GET`/`PUT
/api/knowledge/collections/{id}/groups` (its owner or the administrator), `GET .../folders` and `POST .../reindex`
(its owner or a group that may write it). Code: `engine/knowledge/index_collection_groups.py`.

The top candidates of a search are reordered by a cross-encoder reranker when one is on this computer (never
downloaded by CarlEgid; `knowledge.reranker: auto` takes the first available):

| Backend | What it needs | Where it runs |
|---|---|---|
| `llamacpp` (preferred) | a reranker GGUF in `paths.models_dir` or the Hugging Face cache (a file or folder name with "rerank", or `knowledge.reranker_model` pointing at a `.gguf`) and llama.cpp's `llama-server` | its own `llama-server --reranking` (`POST /v1/rerank`), on the CPU by default: it never takes the chat model's VRAM; started at the first rerank, stopped after `knowledge.reranker_idle_s`. On the CPU it took about 1.5 s a passage (measured 2026-12-08 with Qwen3-Reranker-0.6B Q8_0 on the idle CPU of the development laptop, an Intel Core i7-12700H), so `auto` uses it only with `knowledge.reranker_gpu_layers` other than 0; `knowledge.reranker: llamacpp` uses it on the CPU too |
| `local` | `sentence-transformers` or `FlagEmbedding` in the engine's Python and a model on disk | GPU when it fits, else CPU |
| `ollama` | an Ollama model with "rerank" in its name | asked yes / no per excerpt, only when it fits beside the loaded models |

Suggested model: Qwen3-Reranker-0.6B, Q8_0 GGUF (0.64 GB, Apache-2.0, multilingual), about 1.3 GB of RAM while its
server runs:

```bash
huggingface-cli download ggml-org/Qwen3-Reranker-0.6B-Q8_0-GGUF qwen3-reranker-0.6b-q8_0.gguf --local-dir ~/models/Qwen3-Reranker-0.6B
```

Settings (`knowledge:`): `reranker_gpu_layers` (0 = CPU only, the GPUs hidden from the server; -1 = every layer on the
GPU, then a ComfyUI generation, a chat model's load that does not fit or a chat turn whose model is not whole in VRAM
stops it first, never during a request), `reranker_threads`, `reranker_context` (one 2048-token slot per
question + excerpt pair; passages are cut to fit), `reranker_idle_s`, `reranker_budget_s` (seconds a rerank may take:
once the server's speed is measured only the candidates that fit are reranked, at least 4; a CPU too busy for even
those keeps the fused order; a search waits for the server's start at most 3x this, 15 s at least, then keeps the
fused order while the server goes on starting for the next search). A failing server is logged once and left out for 10 minutes: the next backend, else the
fused order; a search never fails because of the reranker. Checks: `scripts/bench/reranker_live_check.py` (timings
on this computer) and `scripts/bench/rag_rerank_ab.py` (the document benchmark with and without the reranker).

### PDF toolkit

Two tools, offered when a request names a PDF operation ("unisci questi PDF", "fill in the form", "make the scan
searchable"); `engine/formats/pdf_ops` does the work on pypdf, no extra package:

- `pdf_ops` (asks like any write): `merge` (bookmarks kept on their new pages; `bookmark_files` adds one per file),
  `split` (page ranges such as `1-3, 5, 8-` or `every` n pages; each part keeps the bookmarks of its pages), `rotate`,
  `watermark` (a text, Latin characters, or the first page of another PDF, over or under the content, with its
  opacity), `encrypt` (AES-256, an open password, an owner password, what readers may do) / `decrypt`, `fill_form`
  (text, check box, radio, list fields; a name not in the form, a value outside the options, a read-only or signature
  field is reported, never guessed; `flatten` draws the values into the pages and removes the fields), `flatten`, and
  `ocr` (a searchable text layer on the scanned pages: Poppler's `pdftoppm` renders each page at 300 dpi, Tesseract
  writes an invisible text layer, pypdf lays it over the page; the page image is not touched). Every result is a NEW
  file next to the input (`name_merged.pdf`, `name_filled.pdf`...) unless `output` names one; replacing an existing
  file asks first and is undone with the turn's restore point. Every result is read back before it is reported
  (pages, bookmarks, the form's values, the OCR text). An encrypted input is refused until it is decrypted.
- `pdf_info` (read-only, on `carlegid mcp-serve` by default): pages, size, encryption, bookmarks, form fields with
  their kinds, values and options, an XFA form, and the pages that have no text layer.

What it is not: the OCR text is machine-read and can hold misread characters (the page image stays the reference);
`encrypt` protects against casual opening, not against someone who has the password or forensic tools; a watermark
can be removed by anyone with a PDF editor; flattening or filling a signed PDF invalidates its signature; XFA forms
are not filled. OCR needs `tesseract` (with the language packs, e.g. `tesseract-ocr-ita`) and `pdftoppm`
(poppler-utils) on PATH: without them `ocr` says what to install. Passwords never reach the permission dialog, the
logs or the chat history. A 100-page merge takes about 0.03 s.

## Images, video, music, speech

```text
Generate an image of a lighthouse at dusk, 16:9, then a 5-second video of the waves.
Write a 30-second piano piece in a calm mood.
Read this paragraph aloud.            Transcribe meeting.m4a with timestamps.
```

| Tool | What | Runs on |
|---|---|---|
| `generate_image`, `edit_image`, `upscale_image` | text to image, guided or area edits, 4x upscaling | ComfyUI (default Z-Image Turbo; Real-ESRGAN) |
| `generate_video`, `extend_video`, `add_audio_to_video` | text / image to video | ComfyUI (default Wan 2.2 TI2V 5B) |
| `create_3d_scene` | a 3D video of a beach (sea, sky, clouds, gulls, synthetic people, one camera shot) from a short spec; off by default (`scene3d.enabled`, see [SCENE3D.md](../SCENE3D.md)) | Blender (EEVEE on the GPU, Cycles on the CPU) |
| `find_3d_asset`, `fetch_3d_asset` | another model, HDRI or texture for a 3D scene from public catalogues (Poly Haven, ambientCG; Sketchfab with your token), offered by CarlEgid when a scene came out stylized; the download only after your OK, CC BY credited in the video (`assets3d`, see [SCENE3D.md](../SCENE3D.md#assets-from-the-web)) | Poly Haven / ambientCG / Sketchfab APIs |
| `game_playtest` | plays a sandboxed copy of a Godot game and says which checks passed; off by default (`games.godot_bridge`, see [GAME_BRIDGE.md](../GAME_BRIDGE.md)) | Godot 4, bubblewrap |
| `generate_music` | music with or without lyrics | ComfyUI (ACE-Step) |
| `text_to_audio`, `transcribe_audio` | speech synthesis, speech to text | Piper / Kokoro; `faster-whisper` (optional: Parakeet) |
| `separate_audio` | a song split into vocals + instrumental, or vocals / drums / bass / other (weights' licence unclear: personal use) | audio-separator (BS-RoFormer, htdemucs) |
| `save_voice`, `speak_with_voice` | a custom voice from a sample | Chatterbox (optional environment); asks you to declare consent |
| `ocr_document` | text from scans | a vision model or RapidOCR |

ComfyUI is started when needed and the language models are unloaded from the GPU first. Code: `engine/tools/media/`,
`engine/integrations/comfyui/`.

Speech to text has two modes: `fast` (`speech.stt_model_fast`, default `small`; voice input always uses it) and
`accurate` (`speech.stt_model_accurate`, default `large-v3`, local files only), both `faster-whisper`. NVIDIA
Parakeet-TDT-0.6B-v3 (25 European languages, Italian included; punctuation, capitals and word times) can replace
`faster-whisper` for either mode: `speech.stt_parakeet: off | fast | accurate | both` (off by default). It runs in its
own worker with the `carlegid_vllm` environment (`speech.parakeet_python`: torch and transformers 5.22 or later)
from the local folder `speech.parakeet_model` (default `<paths.models_dir>/parakeet-tdt-0.6b-v3`: `model.safetensors`,
`config.json`, the tokenizer and processor files; never downloaded). The chat model comes first on the GPU:
`speech.parakeet_device: auto` starts it there only when the free VRAM covers the chat model's planned footprint plus
the worker's own (its budget `speech.parakeet_gpu_budget_mb`, 1536 by default, plus the CUDA context), otherwise on the
CPU (measured here: 1.22 s on the CPU vs 1.26 s on the GPU for 9 s of audio; `cpu` and `cuda` force one). Never
while a ComfyUI generation or a fine-tuning run holds the GPU. On the GPU its memory is capped at the budget and given back after every request, long
audio is read in 30-second pieces, and a request that still does not fit is read on the CPU; a generation, a chat
model's load that does not fit beside it, a chat turn whose model is not whole in VRAM, or a slow mode while the model
is split stops it first (never in the middle of a transcription). It stops after `speech.parakeet_gpu_idle_s` unused
on the GPU (120 s), after `speech.stt_fast_idle_s` on the CPU. A language outside its
25, a missing environment or folder, or any failure sends that request to `faster-whisper` (logged once; after three
failures in a row it is left aside until the engine restarts). `faster-whisper` runs on the CPU by default
(`speech.stt_device: cpu`); `auto` takes the GPU only when the model fits beside the chat model's planned footprint
(else the CPU), `cuda` forces it; on the GPU each transcription is a shared GPU use, and the models are dropped when
the chat model or a generation needs the VRAM (never during a transcription) and after `speech.stt_gpu_idle_s` unused
(120 s). Compare the engines on your own recordings with
`scripts/bench/stt_compare.py`. Code: `engine/assistant/speech/speech_to_text.py`, `parakeet_worker.py`, helper
`engine/sandbox/helpers/parakeet_stt.py`.

Parakeet-TDT-0.6B-v3 by NVIDIA, licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/); used
unmodified, through the Hugging Face transformers port of the checkpoint.

## Security cameras

The cameras agent (owner only) runs RTSP / ONVIF cameras of the home network and Blink cameras: snapshots, short
clips, motion checks, arming, and questions about what happened, answered from CarlEgid's local camera archive with a
local vision model. Nothing records continuously. Type `/cameras` in the web interface for the camera list.

```text
What happened at the front door camera last night?
Arm the Blink cameras, I'm leaving.
```

In the `/cameras` dialog:

- **Live view**: MJPEG made by ffmpeg from the camera's stream; it stops when the dialog closes or after
  `cameras.live_max_minutes`.
- **Video (HLS)**: a live session. ffmpeg writes a rolling HLS playlist into a temporary folder
  (`data/cameras/live/hls_*`, readable only by your account) that the engine serves to the owner only; the button is
  shown where the browser plays HLS by itself.
- **Show the Blink cameras** > **Live view**: a Blink live view, relayed by blinkpy on `127.0.0.1` and read by ffmpeg
  into a live session; shown as HLS, or as MJPEG made from the session where the browser has no HLS player.
- **USB clips of the sync module**: the clips a Blink Sync Module 2 keeps on its USB drive. **Download** puts one into
  the camera archive (the sync module uploads it through the Blink cloud first, so it takes a while); **Delete from
  the drive** is offered only for clips already in the archive, and always asks first.

A live session ends at its time limit, when nobody has watched it for 45 seconds, when the stream stops, on **Stop** or
when the dialog closes; then ffmpeg is stopped and its folder removed (folders left by an engine that did not stop
cleanly are removed at the next start). At most two live sessions run at once. A camera password never appears on
ffmpeg's command line, and the folder holds only the playlist and the video segments.

Blink limits: Blink is an online service (Amazon cloud, an unofficial API that may change). The dialog contacts it only
after asking you, unless you allowed Blink for good in a chat (revocable in Settings). Blink ends every live view by
itself after a while (how long depends on the camera, its power supply and the Blink plan), and a live view uses the
camera's battery; CarlEgid stops it after `cameras.blink_live_max_seconds` (120) in any case. A camera whose live view
blinkpy cannot relay is refused with the reason.

| Setting | Default | What |
|---|---|---|
| `cameras.live_max_minutes` | 10 | longest live view and RTSP / ONVIF live session |
| `cameras.live_fps` | 5 | frames per second of the MJPEG view |
| `cameras.hls_transcode` | false | true: the HLS video is encoded to H.264 (for an H.265 camera) instead of copied |
| `cameras.blink_live_max_seconds` | 120 | longest Blink live view |

Routes (owner only): `GET /api/cameras`, `GET /api/cameras/{id}/live`, `POST /api/cameras/{id}/hls`,
`GET /api/cameras/blink`, `POST /api/cameras/blink/live`, `GET /api/cameras/blink/usb-clips`,
`POST /api/cameras/blink/usb-clips/download`, `POST /api/cameras/blink/usb-clips/delete`,
`GET /api/cameras/live-sessions/{session}/files/{name}`, `GET /api/cameras/live-sessions/{session}/mjpeg`,
`DELETE /api/cameras/live-sessions/{session}`. Code: `engine/domains/everyday/cameras/` (`hls.py`, `blink_live.py`,
`blink_usb.py`), `engine/api/routes/devices/security_cameras.py`, `interface/js/components/security_cameras.js`.

## Custom agents, saved prompts, recipes

```markdown
<!-- ~/project/.agents/agents/reviewer.md -->
---
name: reviewer
description: Reviews a diff for correctness and missing tests
tools: [read_file, search_code, git_diff]
---
Review the uncommitted changes. List concrete problems with file and line.
```

Then `@reviewer check my last change` in a chat (`@agent:reviewer` in VS Code). An agent's `tools` can only narrow
the tools of the turn; its text never changes permissions. `.claude/agents/` and `.goose/agents/` files are read
too. Saved prompts take `{{variables}}`; recipes (YAML, goose-compatible subset) run with
`carlegid run --recipe file.yaml --params key=value`. Code: `engine/agents/custom/`, `engine/agents/recipes/`.

### Callable roles

```text
@planner split "add CSV export to the reports" into tasks for two workers
@bug-reproducer the invoice total is off by one cent when a discount is applied
@tester the uncommitted changes of src/pricing/
```

CarlEgid has eight roles, each a job name: `planner`, `bug-reproducer`, `patch-integrator`, `tester`, `reviewer`,
`frontend-qa`, `performance-analyst`, `release-reviewer`. Each one is callable alone: `@name` at the start of a
message (the "@" menu lists them after the domain agents), `/agents` (web and terminal chat: pick one and it answers
the next message), `carlegid ask --agent tester "..."`, `delegate_task(agent="tester")`, and the project coordinator,
which runs one on a task with `engine/agents/roles/runner.py run_role(name, brief, context)`. A custom agent of yours
with the same name wins. They follow `agent.custom_agents` (on by default) and are the owner's only, like the agent
files. They never enter a turn's delegation list, so a turn that does not name one is unchanged.

| Role | What it does | What it returns (its artefact) |
|---|---|---|
| planner | reads only; writes a plan another agent can execute | `plan`: module contracts, tasks with their own files, acceptance criteria, dependencies (order computed by code), risks |
| bug-reproducer | a minimal reproduction, a regression test that fails before the fix | `reproduction`: command, first result, test; or the missing conditions |
| patch-integrator | combines the workers' patches | `integration`: the code's report (ownership, applied, conflicts, checks, snapshot) and its explanation |
| tester | writes and runs the tests of a change | `test_verdict`, bound to the snapshot it tested |
| reviewer | independent review, reads only | `review_verdict` with findings, bound to the snapshot it reviewed |
| frontend-qa | the app in a browser: paths, console errors, accessibility, layout | `frontend_qa` with the screenshots before and after |
| performance-analyst | GPU wait, inference, tools and tests of two versions on the same load | `performance` with intervals and the uncertainty |
| release-reviewer | compatibility, migrations, package, notes, rollback, over the release checks | `release_verdict`: go, no_go or conditional |

Every role answers with the hand-off contract (`engine/agents/projects/handoff.py`): a ```` ```handoff-result ```` JSON
block with status, summary, diff, artefacts, evidence, blockers and the checked snapshot. Code checks it
(`engine/agents/roles/contract.py`): the artefact's fields, the plan's dependencies, the tester's and reviewer's
snapshot against the tree as it is when they end (`commit:<sha>` or `tree:<sha>`,
`engine/coding/workspace/work_snapshot.py`). A "done" without evidence, or with a problem the code found, becomes
"unclear" with the problem as a blocker.

The patch integrator's work is code, not judgement (`engine/coding/workspace/patch_integration.py`): every file inside
its worker's assigned set and none touched by two workers (the same rules as the coding team,
`file_ownership.py`), the patches applied in order by `git apply`, the first that does not apply rolled back with
everything before it, the checks run, a failing check rolled back. A missing assigned set, overlapping sets,
uncommitted changes or an empty patch is a question for you. In a chat, put the patches in a block:

````text
@patch-integrator combine these and run the tests
```patches
{"patches": [{"name": "api", "files": ["src/api/"], "branch": "work-api"},
             {"name": "ui", "files": ["src/ui/"], "patch_file": "patches/ui.diff"}]}
```
````

There the check runs first in a temporary index (your files are untouched) and its report is given to the role.
The role then calls the `arena` tool with the action `integrate`: it writes to your folder, so it is asked like any
edit. On your OK, CarlEgid takes a restore point of the files the patches touch and runs the same deterministic
integration for real: the patches applied in order, the checks run (the tests of the request, or the project's),
everything undone if a patch does not apply or a check fails. Without your OK nothing is written.

In a project, the reviewer's task runs the `reviewer` role through `run_role`, with the combined changes of the tasks
before it as its input, so its verdict is bound to the snapshot it reviewed. Its findings are then re-checked by code
(`engine/agents/projects/review_check.py`, the same deterministic check as the coding team): each re-check is added
to the evidence, and a high finding the code does not refute turns a "done" into "blocked".

Phases of two runs, from the terminal: `python scripts/bench/phase_compare.py BASELINE CANDIDATE` (trace files, bench `results.jsonl`, or folders).

### When the team pays off

`python scripts/bench/team_vs_single.py --dry-run` prints the trial: one agent, a targeted delegation and the team on
the same tasks of `bench/suite_v2`, at the same model, machine and budget, with a resume probe (stopped after two
fifths of the budget, then "continue"). The team is a project of the persistent coordinator (explore, fix, test, one
shared budget); its resume probe restarts the engine (in the trials, the staging copy), then resumes the project. It
measures correct patches, false "done", time to the first valid patch (candidates seen during the run, verified after
it by the same hidden checks; the end of the run is the upper bound), tokens and successful resumes per kind of work.
The default set runs in about 3.3 hours (at most 5.4); `--extended` doubles it. It is a trial the owner launches; nothing runs without it.

The rule: automatic orchestration is enabled for a kind of work only where the team (or the delegation) solved at
least 15% more of the runs than one agent, with no more false "done" and a first valid patch at most 1.5 times
later. Everywhere else one agent stays the default; `--report FILE` prints the decision of a finished trial.

Built-in domain agents (science, engineering, humanities...) exist in `engine/domains/` but are used **on demand**
(`agent.domain_agents: true`): CarlEgid offers one only in the turns that need it and loads its code only then. `false`
switches them all off, `agent.domain_agents_disabled` single ones.

## Skills (the Agent Skills standard)

A skill is a folder with a `SKILL.md` file: a short frontmatter (`name`, `description`) and Markdown instructions,
plus optional `references/`, `scripts/` and `assets/`. It is the open format that Claude Code, claude.ai, Codex and
Copilot also read, so a skill made here works there unchanged, and theirs work here. CarlEgid looks for skills in
`.agents/skills`, `.claude/skills` and `.github/skills` of the open project and of your home folder; only the name and
description of each are matched against your request, and the instructions enter the prompt only for the closest one.

The **Skills** entry of the sidebar (under Memory) opens a page with two tabs:

- **Installed**: every skill CarlEgid can use (learned ones, your folders, plugins', built-in ones) with a search box
  and a badge that says whether it follows the standard. **New skill** asks where to save it (`~/.agents/skills` by
  default), a name, a description of what it does and when to use it, the instructions (a template is filled in) and
  optional extra files; it checks the draft as you type, shows what the model will see, and creates a new folder,
  never over an existing one. **Import a skill** takes a folder or a `.skill` / `.zip` archive from a local path, shows
  its files, size and problems first, and writes it only when you confirm. **Export** gives the standard archive.
- **Official repositories**: the skills published on GitHub in the repositories of `agent.skill_catalog_sources`
  (default `anthropics/skills`). Nothing is downloaded until you press Load; the list is kept for a day. Each skill
  shows its license as it is: some official skills (for example the document ones) are source-available under a
  proprietary license, not open source. Install shows the files, the size and the license, then asks. A skill whose
  folder name differs from its `name` (for example `template/` holding `template-skill`) is saved in a folder named as
  the skill, its files unchanged.

**Safety check before installing.** Install and Import first read every file of the skill, without running any, and
list what they find, each point with its file, line and an excerpt:

- **Serious**: text that gives orders to the assistant (an injected instruction), characters you cannot see on the page,
  and code that downloads and runs code, decodes and runs hidden code, reads keys, passwords or browser data, makes
  itself start again later, asks for administrator rights, deletes outside its folder, or sends secrets over the network;
- **To know**: code that connects to the network, runs other programs, evaluates code built while it runs or reads
  environment variables, a comment in a Markdown file that the page hides but the model reads, a file that is not text
  (fonts, pictures and documents are not listed).

When nothing is found the skill is installed as usual. When something is found, the button becomes "Accept and install"
(or "Accept and import") and stays disabled until you tick "I have read these points and I accept this skill and its
code"; Refuse closes the dialog and writes nothing. The engine checks the same thing: an install with findings is
written only with the fingerprint (SHA-256) of the exact files you read, so a skill that changed in the meantime is
checked again. The check is a set of text rules (`engine/memory/skill_editor/install_review.py`): it points at what to
read, it does not prove that a skill is safe.

Imported and installed skills are untrusted data: they are checked strictly, unsafe paths and symbolic links are
refused, and their scripts are written but never run until the agent runs them through its normal, permission-checked
tools. In a chat, the built-in skill `skill-creator` (or `/skill-creator`) interviews you, drafts the files, checks
them and proposes test requests. Code: `engine/memory/skill_spec.py` (the validator; `python -m
engine.memory.skill_spec <folder>` prints its report), `engine/memory/skill_editor/`, `engine/integrations/skill_catalog.py`.
Importing from a URL or a git repository other than the official catalogs is not available yet.

**Example requests.** A skill is found more reliably when it says how people ask for it. Put up to 12 requests, one per
line and in any language, in its frontmatter; other tools ignore the key:

```yaml
metadata:
  carlegid-examples: |
    clean up this table of customers
    questo foglio ha righe doppie, sistemalo
```

Mix short requests with a few long ones, with file names and details, as you would really write them. The instructions
enter the prompt when your request is clearly closer to these examples than to another skill's and to a list of everyday
requests that need no skill. The agents that receive a part of the work get the skill too.
For its own procedures CarlEgid uses a small ready-made classifier instead (with the default embedding model); a skill of
yours that clearly matches goes first.

**Built-in procedures on trial.** CarlEgid ships 41 procedures (3D scenes, tables, minutes, forms; for code: bugs that come
and go, missing tests, tidying up, security, APIs, whole applications, releases, git accidents...) that stay out of the chats until a comparison with and without them shows a gain. `agent.builtin_skills` in
`config/settings.local.yaml`: `proven` (default), `all` (try them too), `off` (no built-in skill at all).

### Testing and improving a skill (Skill Creator)

A skill folder (`SKILL.md`) can be tested before you trust it. The Skill Creator's test bench (Skills page, a skill's
"Test and improve") has three tabs:

- **Test cases.** A case is a realistic request plus the checks its result must pass, stored in the skill folder as
  `evals/<case>/` (`prompt.md`, `case.yaml`, `graders/`, `files/`), the same layout other skill tools use; an older
  `evals/evals.json` is read, never rewritten. A check is either deterministic (a file exists, contains a text,
  matches a pattern, a JSON field has a value, a script in the case's folder exits with 0 in a sandbox without
  network) or a statement the model grades, quoting its evidence. A case with errors is listed with them and never run.
- **Runs.** "Run" starts every chosen case **with** the skill and **without** it (or, after an Improve, the new
  version against the one before), 1 to 5 times, each time in a fresh sub-agent with its own working folder, through
  the same path a forked skill takes. The model is the chat's own unless you pick another. Runs are a background
  job you start and can cancel: a chat you open meanwhile goes first, and an image generation or a GPU job makes it
  wait. Nobody can answer a permission request during a run, so it is refused and named in the results.
- **Review.** Per iteration: pass rate, time and tokens per configuration (mean and standard deviation over the
  repetitions) and the difference the skill makes; per case the outputs side by side (answer, text files, pictures),
  every check with its verdict and evidence, and a note you write. "Blind comparison" asks a judge model to choose one
  of two outputs without knowing which is which, then explains why. "Improve the skill" drafts a new
  `SKILL.md` from your notes and the failed checks; it is saved only when you click Apply, through the skills editor
  (the old version stays in its Versions), and a new iteration starts.
- **Trigger.** Whether a turn would offer the skill is measured on CarlEgid's real trigger (the turn's own
  embedding search), not on a model's guess. The model writes about 20 requests (half should offer the skill, half
  are near misses); you edit them; "Measure now" scores the description. The description loop uses six requests in ten
  to propose new descriptions (up to 5 rounds) and keeps the one that scores highest on the other four; you
  see before and after and apply it with a click (1024 characters at most, no angle brackets).

"Download .skill" packs the folder (without `evals/`, caches and hidden files) as a zip with the folder at its root.
The results live in the data folder (`skill_evals/`, included in backups), never in the skill folder. Settings:
`agent.skill_evals` (on), `skill_evals_repetitions`, `skill_evals_grader_model` (empty: the run's model),
`skill_evals_max_steps`, `skill_evals_run_timeout_s`, `skill_evals_computer_access`. Code: `engine/memory/skill_evals/`.

## Web, research, automations

`web_search`, `fetch_webpage` and `deep_research` (plan, parallel searches, report with citations) reach the
Internet only when you ask for them. Reminders and scheduled tasks run even when no chat is open. Code:
`engine/tools/web/`, `engine/assistant/scheduler/`.

### The red WEB button: every attempt shown, and a trap

With the WEB button red, nothing of your chats goes online: not the web tools, not the code or the commands the model
runs, not the programs they start, not the built-in browser, not the pictures and videos linked in an answer. Every
attempt is stopped and written down, and the button shows a red count: click it (or reopen the page) to see each
attempt with its time, the chat, the model and the tool that made it, the address it was trying to reach and the data
it was about to send or ask. The list stays on this computer (`data/network_attempts.jsonl`, readable by your user
only); "Svuota" empties it.

While the button is red, the programs the model starts run inside a trap: a sandbox with no network where a fake
Internet answers instead of the real one. A name looked up gets a made-up address, a web request (also HTTPS, read
through a certificate trusted only inside that sandbox) or an e-mail being sent is read whole and answered with an
empty reply, any other connection gives its address and the first bytes it sends. Nothing can leave: the sandbox has
no way out. So a local model altered to send your data somewhere shows where and what, and the model is told
afterwards that those replies were not real. Limits: a program that accepts only the real site's certificate leaves
only the address; UDP other than name lookups is not read. The same sandboxes without network also hide the system
services that could look a name up from outside (systemd-resolved, the system bus, avahi, nscd). Code:
`engine/core/platform/net_block.py`, `net_attempts.py`, `engine/sandbox/network/trap.py`, `trap_runner.py`.
