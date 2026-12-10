# The GitHub Action on a throw-away repository (2026-12-09)

What was run to check the two example workflows of `integrations/github-action/`, what came out, and what changed
because of it. Notes from one computer, not claims.

## How

- **The engine.** A throw-away CarlEgid on the staging ports (8783 engine, 8784 interface), built from
  carlegid-main at 22b93a8b5, running the real shared Ollama with `qwen3.5:4b` on an RTX 3070 Laptop (8 GB).
- **The repository.** A throw-away git repository, `gha-demo`: `calc.py` with `add()` and `average()`, and a pytest
  file.
- **The step.** Run as a runner runs it: `run_action.py` with the `INPUT_*` variables the workflows give it, and
  `GITHUB_OUTPUT` pointing to a file. GitHub itself was not involved: no runner, no push, no pull request, no comment.
- **review-pr.yml.**
  - A branch replaced `average()` with a loop over `values[1:]`, which skips the first value.
  - Its diff went in as `context-file`, with `command: ask`, `permission-mode: plan` and read tools only.
- **issue-to-pr.yml.**
  - An issue text went in as `context-file`: "average([]) raises ZeroDivisionError; it should return 0.0".
  - It ran with `command: run`, `permission-mode: accept_edits` and edit tools only.

## What came out

| Workflow | Time | Exit code | Result |
|---|---|---|---|
| review | 24 s | 2 | The review named the real bug (`values[1:]` skips the first value, wrong result for every input) with the file and line, plus the empty list, and proposed the fix. |
| issue | 42 s | 2 | `calc.py` was edited on the branch: `average()` returns 0.0 for an empty list. No test was added; the automatic report check said so in the answer. |

**Exit code 2** means a call was refused. Nobody answers a permission question in CI, so a call that asks is denied.

**Why it asked here: the test's location, not the action.** Every `read_file` asked, in every permission mode, even
with `read_file` in `allowed-tools`.
- The repository lived inside this session's scratch folder, under a hidden folder of the home (`~/.claude_tmp/...`).
- CarlEgid always asks before it reads a path with a hidden folder in it, as a sensitive path (`tools/files/files.py`
  `_sensitive`). An allow rule never skips that.
- A runner's work folder (`~/actions-runner/_work/<repo>/<repo>`) has no hidden folder, so this does not apply
  there. It does apply to a checkout placed under a dot-folder.
- Not run: the same two steps from a folder without a hidden part. That needs a folder outside this session's scratch
  space, which was not used without the owner's word.

## What changed because of it

1. **Exit code 2 no longer throws the work away.**
   - Both examples used to act only on exit code 0. Now they act on anything but 1 (an error).
   - The review is posted when its text is there.
   - The fix becomes a pull request whose body notes that a call was refused, so the change may be partial.
2. **`result` is the last answer, not every step's tokens.**
   - The CLI's `--output-format json` used to join the tokens of every step, so a turn that started over repeated
     its first draft. The review's text was "...(reproducing the bug):## Code Review...", twice.
   - `result` is now the last answer the engine saved, as in the web interface's history (`carlegid_cli/headless.py`,
     `turn.py`).
3. **CarlEgid's own project notes stay out of the pull request.**
   - After a coding turn, CarlEgid writes `CarlEgid.md` for a project that has none (`agent.auto_carlegid_md`, the
     owner's decision of 2026-11-21).
   - The issue workflow now leaves a new `CarlEgid.md` out of the commit and does not delete it.
   - The "changed nothing" comment now looks at what is staged, so the notes file alone opens no pull request.
4. **The repository's name.** The examples said `OWNER/CarlEgid`; the repository is `CarlEgid_MCB`.
5. **Using it from another repository.** The action's README now gives the one switch a private repository needs:
   Settings > Actions > General > Access.

## Still to do (owner's word)

- **A version tag** `v1`: approved by the owner on 2026-12-10; the examples and the READMEs pin `@v1`, and the tag
  goes on the release that carries this change.
- **No Marketplace listing**, per the owner's answer of 2026-12-09. A listing would also need a public repository.
- **Re-running both steps from a folder without a hidden part**, to see exit code 0. Approved on 2026-12-10; it runs when the owner
  says so, inside his 5-hour budget for all the trials.
