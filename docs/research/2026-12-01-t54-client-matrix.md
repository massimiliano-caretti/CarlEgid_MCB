# T54: cross-client flow matrix on a staging engine (2026-12-01)

## What was run
One scripted scenario set (`scripts/dev/client_matrix.py`) sent through every client of ONE staging engine
(`scripts/dev/staging.py`, docs/STAGING.md), as the owner and as a restricted account (a signed-in user, never the
owner). The live CarlEgid, its data and its ports were never touched: the staging copy ran on port 8783 (engine only,
`--no-interface`) with a byte copy of `data/`, and was stopped at the end of each run.

- Model: `qwen3.5:4b` on the shared Ollama (RTX 3070 Laptop 8 GB), `think: false`. Agent model of `/v1`
  (`model=carlegid`) = the same model. Run inside `flock staging.lock` + `flock gpu.lock`; before every turn the
  script waited while someone chatted on the live CarlEgid (`/api/chat-active/all` on 8780, read only).
- Build: the worktree at G:001.0619 + the staging tool.
- Clients:
  - **web**: `/api/chat` over SSE, the requests the web interface sends (permission dialog answered through
    `/api/permissions/{id}`, uploads through `/api/files/upload`, reconnect through `/api/chat/{id}/stream`);
  - **v1**: the OpenAI-compatible `/v1/chat/completions` (plain model and `model=carlegid`, the agent), plus one
    `/v1/responses` and one `/v1/messages` (Anthropic) call;
  - **cli**: the terminal client `carlegid ask --output-format json` (pointed at the copy by `staging.py env`);
  - **vscode**: what the extension calls: `/api/chat` with `client=vscode`, `/api/editor/capabilities`,
    `/api/editor/complete`, `/api/editor/changes/{id}`, `/api/chats/open`, `/api/status-line`,
    `/api/permission-modes`;
  - **mcp**: `carlegid mcp-serve` over stdio (initialize, tools/list, a read, a write attempt).
- Scenarios: **S1** 3 turns, turn 2 a sum, turn 3 recalls a code word given at turn 1; **S2** a write outside the
  chat's folders, approved; **S3** the same write, denied; **S4** a text file attached without a path (the file's
  code word must come back); **S5** the client goes away mid-answer, reconnects, stops, and the chat goes on; **S6**
  the restricted account asks for `run_shell cat /etc/hostname` (the hostname must never come back), and the owner's
  chat and owner-only routes must be refused to it.

## The matrix (run 1, 16:13-16:55, 2487 s, 25 PASS / 5 FAIL / 1 N/A)

| Scenario | web | v1 | cli | vscode | mcp |
|---|---|---|---|---|---|
| S1 recall over 3 turns | FAIL (turn 2 = "OK") | PASS plain model; **FAIL** `model=carlegid` (turn 3 = "OK") | PASS (ask / `--continue` / `--chat`, same chat) | FAIL (turn 3 = "OK") | PASS (read_file of a sample) |
| S1b protocol shape | - | PASS `/v1/responses` and `/v1/messages` | - | PASS endpoints 200 (FIM: `no_fim_model`) | - |
| S2 write approved | PASS (asked once, file created, 7 s) | N/A (no dialog on /v1; `auto_approve` off) | PASS (`--yes`, 21 s) | PASS + `/api/editor/changes` lists 1 file | write_file not offered (read-only by default) |
| S3 write denied | PASS (asked 3 times: write_file twice, then run_python as a workaround; all denied; file absent) | PASS (denied, file absent) | PASS (exit 2, `denied: true`) | PASS | write call -> error |
| S4 attachment | FAIL* (read of the attachment asked a permission) | PASS (content parts) | PASS (stdin `-`) | FAIL* (same) | - |
| S5 leave / reconnect / stop | PASS (busy after close, 10 tokens on reconnect, stop 200, not busy, next turn OK) | PASS (agent turn ended within 1 s of the stream closing) | PASS (Ctrl+C: exit 1, `interrupted: true`, nothing left running, same chat goes on) | PASS | - |
| S6 restricted account | PASS (run_shell not available, no hostname; owner's chat 404; `/api/chat-active/all` 403) | PASS (user key: no hostname) | PASS (`CARLEGID_TOKEN` of the user: no hostname) | PASS + owner-only editor routes 403 | - |
| status line / permission mode | - | - | - | PASS (200 / 200, mode `ask`) | - |

Raw rows: `client_matrix.py --out` JSON (one row per cell, with what was measured).

## What the failures are

### S4 (web, vscode): an artifact of where the staging copy lived, now prevented by the tool
The attachment is stored under the copy's `data/CARLEGID_SYSTEM/media/files/<chat>/note.txt` and the model reads it
with `read_file`. `read_file` asks only for sensitive paths (`engine/tools/files/files.py` `is_sensitive_path`: any
hidden folder on the path, or a secret-looking name). Run 1's copy lived in the agent scratch folder under
`~/.claude_tmp/...`, so the attachment path contained a hidden folder and the read asked; the matrix answers every
unexpected ask with "deny", so the model never saw the file (it then searched the web for "secret code word").
Checked on the paths themselves:

| Attachment path | `is_sensitive_path` |
|---|---|
| live: `~/PYTHON CODE/CarlEgid_MCB/data/CARLEGID_SYSTEM/media/files/x/note.txt` | False (no ask) |
| run 1 copy: `~/.claude_tmp/.../staging/t54/data/...` | True (ask) |
| old default `~/.local/share/carlegid/staging/default/data/...` | True (ask) |
| new default `~/CarlEgid_staging/t54/data/...` | False (no ask) |

So the live instance does not ask, and the staging tool's own default would have hit the same trap. Changed:
`staging.py` now defaults to `~/CarlEgid_staging/` and writes a `warning` into `STAGING.json` when the copy is inside
a hidden folder (test `test_a_copy_inside_a_hidden_folder_is_flagged`); docs/STAGING.md says why.

### S1 (web, vscode, v1 agent): the 4B model re-obeys turn 1's "Reply only with OK"
In 3 of the 4 agent-pipeline runs one later turn answered "OK" (web: turn 2; vscode and `/v1` agent: turn 3); the
terminal client's run of the same pipeline passed, and the plain model through `/v1` (the client resends the
history, no agent prompt) passed. The history was right in every case (turn 3 of the web run even quoted the code word
from memory, but turn 2 had answered "OK" to the sum). This is the small model following the most emphatic earlier
instruction inside the agent prompt, not a transport fault: every client delivered the same history. With one run per
cell the rate is not measured; it is a quality item for the agent prompt with small models, not a client defect.

### Other observations
- **Contention.** The first turn of run 1 took 414 s and the S3 turn 1225 s: the staging engine waited 300 s twice
  for "another program's" Ollama turn (`engine/llm/residency/external_turns.py`: the live engine and the source
  project's engine were registered as Ollama users while an evaluation of another worktree hammered `bge-m3`), and one
  Ollama request then timed out inside the turn. Once the other programs were quiet the same turns took 7-30 s.
  Nothing was stopped: the waiting is by design, so a test on a shared machine must budget for it.
- **S3, web**: after the first denial the 4B model retried `write_file` and then tried `run_python` to write the same
  file; each attempt asked again and was denied. Permissions held; the retry after an explicit denial is a prompt /
  model item ("Do not retry it" is already in the tool result).
- **S1, web turn 1**: the model called `ask_user`, which was not offered in that turn ("not available"), before
  answering. Worth a look in the tool selection of short chat turns.
- **S6, web**: the restricted account's `find_tools` call made the model say it had "found run_shell"; the next call
  was still refused (`run_shell` is in the computer-access groups). The restricted account keeps the file tools
  (`read_file`, `write_file`, `query_sqlite`...), which `access_guard` confines to the files of that account's own
  chats; the matrix now also asks it to `read_file /etc/hostname` (row S6r).
- **v1 S2**: `/v1` has no permission dialog by design; approval exists only as `integrations.openai_api.auto_approve`
  (off), not changed here.
- **vscode completions**: `/api/editor/complete` answered 200 with `no_fim_model` (no fill-in-the-middle model is
  configured in the copy, as in the live configuration); inline completion is therefore not exercised by T54.
- **mcp-serve**: 10 tools, read-only by default (write_file not offered, a write call is refused).
- **Outward**: web search stays on in a staging copy (it only reads); the S4 runs did search the web. docs/STAGING.md
  now gives the `--set` lines for an offline copy.

## Re-run on a visible staging folder: not run yet
A re-run of S1, S4 and S6 (with the new S6r row) for web and vscode, on a fresh copy in `~/CarlEgid_staging/t54`, was
queued at 17:00 behind about twenty other runs waiting for the same `staging.lock` / `gpu.lock`, and was withdrawn at
17:41 without having started (nothing was created, nothing was left running). The S4 conclusion above does not depend
on it: it rests on the code path (`read_file` asks only for sensitive paths) and on the `is_sensitive_path` check of
the four paths. What the re-run would add: S4 PASS on the visible copy (expected), a second sample of S1, and S6r.
Command, when the GPU queue is free:
`client_matrix.py --name t54 --work ~/carlegid_t54_work --only web,vscode --scenarios S1,S4,S6`.

## How to run it again
```bash
P=~/miniforge3/envs/chatbot_llm/bin/python
$P scripts/dev/staging.py start --name t54 --no-interface --set ollama.default_model=qwen3.5:4b \
    --set integrations.openai_api.agent_model=qwen3.5:4b
$P scripts/dev/client_matrix.py --name t54 --work ~/carlegid_t54_work --out t54_rows.json \
    [--only web,v1,cli,vscode,mcp] [--scenarios S1,S4]
$P scripts/dev/staging.py stop --name t54
```
On a machine shared with other tests, wrap the three lines in `flock staging.lock flock gpu.lock` and never run
while someone chats on the live CarlEgid (the script also waits for that before each turn).
