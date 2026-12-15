# The first token in the editors (PC-2.4, 2026-12-09 / 2026-12-10)

Item PC-2.4 of docs/documenti_di_piano/PLAN_PREFERRED_CHOICE.md: the latency of the first token in VS Code, the JetBrains IDEs and the
ACP editors (Zed, Neovim, Emacs, JetBrains over ACP). Measure, then cut: pre-warm on panel open, streaming of the first
step.

**Status: the changes are in, NOTHING IS MEASURED YET.** The owner decides when trials run; the commands are below.

## Where the time goes

From the editor's send to the first word on the screen:

1. **The client before the stream**: the editor context POSTed, the chat created or its code folder checked, then
   POST /api/chat. Each request after a pause opens a new connection (the engine closes idle ones after 5 s); over
   HTTPS the VS Code extension built a new trust store (the system's authorities plus CarlEgid's) for every new
   connection.
2. **The engine**: the turn's preparation, and, when the model is not loaded, the LOAD (seconds to tens of seconds:
   the largest part by far on a cold start).
3. **The client after the first token**: VS Code's webview drew the text a frame later; the JetBrains Swing panel
   re-planned its render at every event (a debounce of 80 ms), so a streaming answer appeared only when the stream
   paused or ended.

## What changed

| Where | Change | Default |
|---|---|---|
| Engine | `POST /api/editor/prewarm` (engine/integrations/editor_prewarm.py): a chat panel that opens asks the engine to load the next turn's model (the panel's model, else the chat's, else the one of its last answer, else the start-up's). It loads only an installed Ollama model, only while CarlEgid, the GPU (generations, background jobs, model requests) and Ollama (another program's model or request) are idle, only a model that fits beside the loaded ones (never an eviction, never an unload), one at a time, in the background (the answer is immediate). A turn that starts during the load stops a second load with a corrected context. Ollama down: a skip, never an error. | `residency.prewarm_on_open: false` |
| VS Code | the panel asks the pre-warm when it starts (src/prewarm.js, only when the engine lists `prewarm`); one keep-alive agent per authority with its trust store built once (lib/local_fetch.js; idle connections close after 4 s, before the engine's 5 s); a chat whose history says it has a code folder needs no check before its first send (src/app.js `conversation`); the first words of a text block are drawn at once, and a text block that a tool row, a reasoning block or a model change closes is drawn whole first (media/chat_turns.js `flushAnswer`: before, the last words of a block that arrived in the same frame as the tool call were not drawn until the history was reloaded) | on |
| JetBrains | the chat asks the pre-warm when its tool window opens (ChatHost, CarlEgidProject.prewarm); the Swing panel throttles its render instead of debouncing it, and draws the first words of an answer at once (SwingChatPanel) | on |
| ACP | after session/new and session/load, on the request's worker thread once the response is out: POST /api/editor/prewarm (carlegid_cli/acp_sessions.py `opened`) | on |

The pre-warm is OFF by default: loading a model uses the shared GPU and Ollama before the person has asked anything,
and on an 8 GB card a model loaded "just in case" is memory another program (ComfyUI, a training run, a second
CarlEgid) may want. It goes on after the live check of eval/off_status.yaml.

**Tried and dropped**: skipping the editor context POST before a turn when the same context was sent less than 60 s
ago (one round trip less). The engine keeps ONE editor context per account (engine/integrations/editor_context.py):
with two VS Code windows, or VS Code and a JetBrains IDE, on the same engine, a turn would read the other window's
context. The context is POSTed before every turn, as before.

## How to measure (not run yet)

Two benches; the first needs no GPU, the second a staging copy and the GPU free.

**1. What the clients add** (fake engine on a free loopback port, no model, no GPU, about 1 minute per checkout):

```bash
# BEFORE: a checkout of carlegid-main with the three bench files copied in
git worktree add --detach /tmp/ce-before carlegid-main
cp scripts/bench/editor_first_token{.py,_vscode.js,_jetbrains.java} /tmp/ce-before/scripts/bench/
python /tmp/ce-before/scripts/bench/editor_first_token.py --tls --runs 15 --render debounce --json before.json
# AFTER: this branch
python scripts/bench/editor_first_token.py --tls --runs 15 --render throttle --json after.json
git worktree remove /tmp/ce-before
```

Read `later_sends.overhead_ms` (everything the client adds to the fake model's 300 ms) per client: VS Code (the
extension's real code under Node), JetBrains (the plugin's JDK calls; the Swing render simulated from the event times)
and ACP (`carlegid acp` over stdio).

**2. The pre-warm on a cold model** (staging engine, ports 8783-8785, the GPU free; about 2.5 minutes per trial because
the script waits for the staging keep_alive (2 min) to unload the model, never unloading it itself; 3 reps x 2 arms
= about 15 minutes, plus the staging copy):

```bash
# from this branch's checkout (the staging engine runs the code of the checkout staging.py is in); LIVE = the live
# CarlEgid folder (its data/ is only read, copied by bytes); a new copy "pc24", so the --set applies
flock "$SCRATCH/gpu.lock" flock "$SCRATCH/staging.lock" sh -c '
  python scripts/dev/staging.py start --name pc24 --no-interface --source-data "$LIVE/data" \
      --local-config "$LIVE/config/settings.local.yaml" --set residency.prewarm_on_open=true &&
  python scripts/bench/editor_first_token_live.py --engine http://127.0.0.1:8783 --model qwen3.5:4b --reps 3 \
      --json first_token_live.json;
  python scripts/dev/staging.py stop --name pc24'
```

`cold` = the editors before PC-2.4 (the panel asks nothing), `prewarm` = after; compare `median_open_to_first_s` and
`median_ttft_s`. The model must be one the live CarlEgid is not using at the time.

## Results

None yet.
