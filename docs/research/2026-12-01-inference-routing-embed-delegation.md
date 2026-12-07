# Inference read-outs of 2026-12-01: router outcomes, embeddings behind a full GPU, delegation re-reads

Three TODO_LIST items of the inference area: 226 (T12, router misroutes), 238 (Q12, `/api/embed` 499) and 290
(item 12, P3-20, delegation re-reads). Everything below was read on copies or from the system journal, never on the
live data. The two GPU measurements (Q12, P3-20) are prepared and handed to the GPU queue: on 2026-12-01 between
16:10 and 17:40 the staging and GPU locks had about 18 and 20 waiters (each run up to 30 minutes), so they could not
run in this session. Section 4 gives the exact commands.

## 1. T12: router misroute rate per reason (item 226)

Method: the only chat-space file of the live install (`data/chat_history.sqlite3`; `storage.chat_spaces` is false,
so there is no other space) copied with SQLite's backup API from a read-only connection into the scratchpad, then

    python scripts/bench/profile_runs.py --routing    --data-dir <copy>
    python scripts/bench/profile_runs.py --delegation --data-dir <copy>

Result (copied twice, 06:43 and 16:20; the same numbers both times; task store of 2026-11-27 .. 2026-12-01):

| Router reason | Routed | Misrouted | Rate |
|---|---:|---:|---:|
| personal conversation | 2 | 0 | 0% |

2 automatic routing decisions out of 2 recorded turns; 0 turns with offered agents or delegations. The live install
holds 3 conversations and 2 messages in all (27 November), so it has had almost no real use yet. The 2026-11-22
read-out (8 automatic decisions out of 82 turns, football offers) was taken on the source app's chat spaces, which
this install does not read; domain agents are off since 2026-11-28, so the football finding has no successor here.

Decision: 2 decisions are far below the ~30 needed to tune anything; no router rule changed. The item stays open:
read again with the same two commands after a few weeks of real use. Note for that day: the reason label
"personal conversation" is the router's name for a non-coding chat turn, not a person.

## 2. Q12: embeddings behind a full GPU (item 238)

### 2.1 What the journal says (read only, `journalctl -u snap.ollama.listener`)

`/api/embed` requests that ended in 499 since 2026-11-20: the six already listed in the item, and none after
2026-11-27 13:08.

| When | Duration | Note |
|---|---:|---|
| 2026-11-22 21:07:00 | 7.38 s | |
| 2026-11-22 21:07:18 | 8.39 s | |
| 2026-11-23 07:12:56 | 20.31 s | the 20 s query timeout of embed_guard (`QUERY_TIMEOUT_S`) |
| 2026-11-23 07:25:59 | 20.32 s | same |
| 2026-11-23 07:26:00 | 20.2 s | same |
| 2026-11-27 13:08:52 | 20.33 s | read in detail below |

The 2026-11-27 case, line by line:

- 13:03:31 qwen3.5:9b loaded through Ollama with 7.4 GiB free; chat calls at 13:03:52 and 13:04:42.
- 13:08:32 Ollama: "updated VRAM based on existing loaded models ... available 2.0 GiB", then "llama-server model
  fits alongside existing models predicted 1.1 GiB" and it starts a runner for the embedding model on the GPU.
- In the same second the new runner's own CUDA probe reports `CUDA0 ... 7840 MiB, 1019 MiB free`: Ollama's view of
  the free memory was about 1 GiB too high (something outside its accounting held that memory).
- 13:08:32.9 to 13:08:52.8 the runner stays at "llm server loading model"; at 13:08:52.8 the client closes the
  connection (the 20 s query timeout), Ollama aborts the load ("Load failed ... timed out waiting for llama-server
  to start") and logs the 499.
- 13:08:54 the 9B is loaded again with 7.4 GiB free and the waiting `/api/chat` answers after 24.85 s.

So this 499 is not a request queued behind a keep_alive (the 2026-10-30 case embed_guard documents): it is a GPU load
of bge-m3 that Ollama believed would fit, into memory that was in fact taken, and that hung until the client gave
up. The chat turn that followed paid about 20 s. The journal cannot say whose request it was (CarlEgid and the
source app share this Ollama, and both carry the same 20 s guard).

What CarlEgid's placement does in that state (code read, `OllamaClient._embed_options`, embedding_device `auto`):
with the 9B loaded and not split, and bge-m3 not loaded, it asks `residency.fits_alongside("bge-m3")`, which needs
size x 1.15 + 400 MB + 457 MB of headroom below nvidia-smi's free memory. With 1019 MiB free that is false, so
CarlEgid would have sent `num_gpu: 0` (CPU). Two gaps remain, and the staging run below is built to show whether
either still produces a 499:

1. the cold race: no chat model loaded yet at the turn's start (`chats` empty), so the embedding goes to the GPU
   with `{}` while the 9B is about to be loaded by the same turn;
2. nvidia-smi read up to 2 s earlier (`PS_CACHE_SECONDS`) than the load, while another process takes memory.

No code changed for Q12 in this session: without a reproduction on staging there is no measured gain to switch
anything on.

### 2.2 The staging reproduction (prepared, queued)

`q12.py` on a staging engine (fresh data, ports 8783-8785, `agent.trace: always`, no warm-up), with
`memory.embedding_device: auto` as shipped:

1. six memories saved (each one embedded with bge-m3);
2. one turn on qwen3.5:9b, which fills the VRAM;
3. five turns that recall those memories (one query embedding each);
4. three cold turns: qwen3.5:9b and bge-m3 unloaded (`keep_alive: 0`), then a recall turn, so both loads race at
   the turn's start (gap 1 above).

After every step it records Ollama's `/api/ps` (bge-m3's `size_vram`: 0 = CPU) and the GPU's used memory; at the end
the journal's `/api/embed` lines since the start (status, seconds) and the staging log's embedding and residency
lines (`Embedding request timed out` is embed_guard's warning). Pass: no 499 and no `/api/embed` over 5 s.
Two arms: `q12-ollama` (the 9B on Ollama: the case of the item) and `q12-llamacpp` (the 9B on CarlEgid's own
llama-server, the owner's live setup since 2026-11-30; there `own_server_holds_gpu` sends every embedding to the
CPU). About 8 minutes per arm.

Watch for when it runs: on 2026-12-01 a ComfyUI started by another task (port 8784, pid 1286609, 2088 MiB of
VRAM, running since about 05:20) was still holding the GPU. If it still runs, the 9B is split by force; the snapshots
record the used memory, so the result must be read against it.

## 3. P3-20: delegation re-reads (item 290)

### 3.1 Built for the measurement (commit 5c28ac849 on this branch)

- `scripts/bench/prefix_breaks.py --by-label`: the breaks and seconds lost per agent label (the main chat is
  `main`, a fork `fork`, a delegated run its agent's name), the first step call of every traced turn (cold loads,
  prefill seconds, new tokens, `prefix_break` reasons), and the main chat's turns that follow a delegated run of the
  same chat, by that run's label (what the main chat re-read because the run took the model's one cache slot).
  Tests: `tests/tooling/test_prefix_breaks_labels.py`.
- `engine/agents/delegation/background.py`: a background run logs, when it starts and when it waits between two
  steps, `residency.second_slot_available()` ("second Ollama slot: False/True"), so the run shows what one Ollama
  slot costs it. Tests: `tests/unit/agents/delegation/test_background_agents.py`.

Proof that the read-out runs, on a copy of the live traces (2 traced turns, 27 November):

    label            turns  cold  prefill s  prompt tok  new tok  prefix_break reasons
    main                 2     1       13.4       22115    22115  {'tools': 2, 'num_ctx': 1, 'system': 1, ...}
    main chat turns after a delegated run: (none)

### 3.2 The staging run (prepared, queued)

`p320.py` on a staging engine (fresh data, `agent.trace: always`), model qwen3.5:4b, one chat:

- a context turn;
- 2 x `delegate_task` with `fork=true` (agent coder), each followed by a follow-up turn of the main chat;
- 2 x `delegate_task` with `background=true` (agent coder, plain-text task), each followed by a follow-up turn; the
  script waits until the background run and any report turn it wakes are done;
- 2 x `delegate_task` to a custom agent imported for the run (`brief-writer`, no tools), each followed by a
  follow-up turn.

Then `prefix_breaks.py --root <staging>/data/traces --by-label` and the staging log's "Background run ... second
Ollama slot" lines. Expected: second slot False (the shared Ollama runs without `OLLAMA_NUM_PARALLEL`; restarting it
with 2 slots is not allowed: that question is item 286, 3a). What to write into the TODO line: breaks and seconds
lost per label (`fork`, `coder`, `brief-writer`) and for the main chat after each kind of run. About 15-20 minutes.

## 4. How to run the two queued measurements

Scripts (scratchpad, not versioned): `<scratchpad>/staging_wf1af230a7_inference/` with `stage.py` (copies this worktree's
export tree into `./app`, fresh data folder, settings = `config/settings.yaml` with ports 8783-8785, trace always,
warm-up off, HOME an empty folder; the engine runs through `tests/interface/smoke_engine_child.py`, so it reaches
loopback only), `client.py` (staging client; checks `/api/chat-active/all` of the live CarlEgid before every turn and
stops when a chat starts there), `q12.py`, `p320.py` and `run_all.py` (takes `staging.lock` and `gpu.lock` both or
none, waits for a quiet live CarlEgid and for free ports 8783 and 8785, runs each phase under `timeout 1500` on its
own staging engine and always stops it).

    cd <scratchpad>/staging_wf1af230a7_inference
    ~/miniforge3/envs/chatbot_llm/bin/python -u run_all.py "<this worktree>" q12-ollama q12-llamacpp   # ~16 min
    ~/miniforge3/envs/chatbot_llm/bin/python -u run_all.py "<this worktree>" p320                      # ~20 min

With `LOCKS_HELD=1` the caller already holds both locks. Results: `q12_ollama.json`, `q12_llamacpp.json`
(`verdict`), `p320.json`, `p320_traces/`, `p320_breaks.txt`.

Dry check done without the locks: the scripts compile; the export copy (4.7 s, no `data/` copied) and both settings
rewrites were run and checked (ports 8783/8784/8785, `trace: always`, `warm_up_default_model: false`; the llamacpp
arm sets the llama-server binary and `models: [qwen3.5:9b]`), and the copied tree carries the second-slot log line.
Starting the engine needs ports 8783 and 8785, which belong to whoever holds `staging.lock`, so the start-and-stop
itself was not tried.
