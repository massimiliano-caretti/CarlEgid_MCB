# CarlEgid GitHub Action

A composite action that runs `carlegid ask` or `carlegid run` headless in a workflow, against a CarlEgid engine the
runner can reach, and gives the answer back as step outputs. It runs the `carlegid` CLI of this repository
(`integrations/cli`, standard library only) with the runner's Python 3.10+; nothing is installed.

## Where it runs: a self-hosted runner on the owner's computer

CarlEgid runs on the owner's computer and never listens to the Internet, so a GitHub-hosted runner cannot reach it.
The realistic setup is a **self-hosted runner on the same computer** as the engine:

1. GitHub: repository Settings > Actions > Runners > New self-hosted runner; follow the commands it shows (download,
   `./config.sh --url ... --token ... --labels carlegid`, then `./run.sh`, or `./svc.sh install` as a service).
   The runner connects OUT to GitHub; no port is opened.
2. The engine on the same computer: `engine-url: https://127.0.0.1:8780` (the CLI trusts the local certificate
   authority of a loopback engine, as on the command line).
3. A token: from this computer no token is needed by the engine's rules, but a runner is another program acting
   for the owner, so give it an **API key** (Settings > Integrations in CarlEgid) stored as the repository secret
   `CARLEGID_TOKEN`. It reaches the CLI only as the `CARLEGID_TOKEN` environment variable.
4. Run self-hosted runners only for repositories you own: a workflow of a pull request from a fork would run on your
   computer. Keep "Require approval for all outside collaborators" on (Settings > Actions > General), or trigger the
   review only for branches of the repository.

No cloud service is involved; the model runs where CarlEgid runs.

## Inputs

| Input | Default | Meaning |
|---|---|---|
| `prompt` | (required) | the question or task |
| `engine-url` | (required) | the engine, e.g. `https://127.0.0.1:8780` |
| `token` | "" | API key / session token (a secret) |
| `command` | `ask` | `ask` (one question) or `run` (a coding task in `cwd`) |
| `model` | engine's | the model, `auto` = CarlEgid chooses |
| `permission-mode` | `ask` | `ask` (in CI nobody answers: the requests are denied, exit code 2), `accept_edits`, `plan`, `full` |
| `allowed-tools` / `disallowed-tools` | "" | rules of this request, comma separated: names or Claude Code rules (`Bash(git status:*)`, `Read(src/**)`) |
| `max-turns` | "" | at most N agent steps |
| `output-format` | `json` | what the step prints: `text`, `json`, `stream-json` (the outputs are filled in every case) |
| `append-system-prompt` | "" | instructions appended to CarlEgid's system prompt |
| `context-file` | "" | a file given as context on stdin (e.g. a diff) |
| `cwd` | workspace | the folder the task works in |
| `resume` | "" | continue this chat id |
| `python` | `python3` | the interpreter that runs the CLI |
| `fail-on-error` | `true` | fail the step on exit code 1 (error) or 2 (denied) |

## Outputs

| Output | Content |
|---|---|
| `result` | the answer's text |
| `json` | the CLI's final object (`result`, `conversation_id`, `exit_code`, `denied`, `error`, `stats`), or the JSON lines with `stream-json` |
| `conversation-id` | the chat the turn went into (it is in CarlEgid's history) |
| `exit-code` | 0 ok, 1 error, 2 permission denied |

## In one line

```yaml
- uses: OWNER/CarlEgid_MCB/integrations/github-action@v1   # OWNER: your GitHub account
  with: { engine-url: "https://127.0.0.1:8780", token: "${{ secrets.CARLEGID_TOKEN }}", prompt: "Summarise this repository" }
```

The repository is private, so another repository of yours can use the action only after one switch: in this
repository, Settings > Actions > General > Access > "Accessible from repositories owned by the user". GitHub then
downloads this repository at the given ref on your runner (`integrations/cli` comes with it). Inside this repository
itself, `uses: ./integrations/github-action` is enough.

`@v1` is the version tag: it moves only to a release whose inputs and outputs stay the same as above, so a workflow
pinned to it does not break; a change that breaks them gets `@v2`. `@main` follows every update.

## Example: review a pull request

[examples/review-pr.yml](examples/review-pr.yml): the diff of the pull request goes to CarlEgid in plan mode with read
tools only; the next step posts `result` as a comment with `gh pr comment` and the workflow's own token. The action
never pushes, commits or comments by itself: what happens to the answer is always a step of your workflow.

```yaml
- uses: OWNER/CarlEgid_MCB/integrations/github-action@v1  # ./integrations/github-action inside this repository
  id: carlegid
  with:
    engine-url: https://127.0.0.1:8780
    token: ${{ secrets.CARLEGID_TOKEN }}
    prompt: Summarise what changed in this release
    permission-mode: plan
- run: echo "${{ steps.carlegid.outputs.result }}"
```

## Example: from an issue to a pull request

[examples/issue-to-pr.yml](examples/issue-to-pr.yml): label an issue `carlegid` and CarlEgid works on it on a new
branch (`command: run`, `accept_edits`, edit tools only, so it runs no command); the next step commits, pushes the
branch and opens a draft pull request with the workflow's own token, or comments on the issue when nothing changed.
Only the repository owner's label starts the job, because the issue's text becomes a prompt. Nothing is merged and
nothing is marked ready. To go on from the draft (the evidence of its exact commit, CI failures told apart from those
already on the base, a bounded fix attempt), open the branch in a CarlEgid chat: see
[the manual](../../docs/manual/capabilities.md#from-an-issue-to-a-pull-request-and-back-from-ci).

## Tried on a throw-away repository

Both examples were run on this computer against a throw-away CarlEgid (staging ports) and a throw-away git
repository, by running the action's step (`run_action.py`) with the inputs the workflows give it, as the runner
does; GitHub itself was not involved. What was run and what came out: `docs/research/2026-12-09-github-action.md`.

## Tests

`tests/clients/test_github_action.py` parses action.yml (required inputs, outputs, composite step) and checks the
command `run_action.py` builds and the outputs it writes, with a fake CLI; both example workflows parse, give the
action only inputs it declares, never use `permission-mode: full`, and push or comment only in a step of their own.
