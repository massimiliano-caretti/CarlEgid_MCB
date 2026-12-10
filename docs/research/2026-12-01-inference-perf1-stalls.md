# PERF1: the rest of the event-loop stalls, measured (2026-12-01)

TODO item 78 left three pieces of code: the situation model's whole-chat reading every turn, the
`create_subprocess_exec` callers that still fork on the loop, and the start-up stalls. The first two are done and
measured before and after; the start-up gate was measured, showed a regression, and was taken back. The machine was shared with other agents (load average 70-110 on 20 cores during
the runs), so the absolute numbers are high; the before / after pairs ran back to back.

## 1. The situation model reads each message once

`engine/agents/virtual_context/situation.py` rebuilt its model from the whole chat on every turn: every message went
through the cue and fact regular expressions again (the Presence agent's affect cues alone were a third of the time).
Now the reading of one message (its content words and stems, the done / deferral / left-open / topic-shift / goal
cues, its mood, and per sentence the names, the fact score, the goal / request / question flags, or an assistant's
promises) is a pure function of its role and text, kept in an LRU cache (`_read`, 4096 messages). The stems of an
item's text are kept too (`_text_stems`), and `_close` compares the words only when the message could close the
item. `build` still folds the messages in order, so the model is the same.

Equivalence: the new module against a copy of the old one on 89 prefixes of 5 chats (the bench chats of 1000 and
300 messages, three random mixed chats of 400-900 messages with facts, promises, deferrals, done cues, goals, topic
shifts and pauses): the segments (with their words in `most_common` order), the items, the turn block, the pinned
record and the counts were identical every time. A unit test checks that a turn later only the new messages are
read and that the notes equal a cold reading.

| bench/engine_micro (median of 5, a turn later) | before | after |
|---|---|---|
| situation_next_turn_600 | 728-1632 ms | 8.5-14.9 ms |
| situation_next_turn_896 (new case) | 1186 ms | 32-47 ms |
| turn_block alone at 896 messages (5 runs) | 1366-1380 ms | 8.2-23.7 ms |

(The live figure was 230 ms a turn at 896 messages on a quiet machine; the ratio is what carries over.)

## 2. Children started off the loop

The fork cost is a property of the engine's size, not of the caller: under uvloop `create_subprocess_exec` forks
the whole engine on the loop's thread. New bench cases measure the loop's worst stall (a 1 ms ticker) while one
child is started and read, with ballast pages really mapped:

| loop's worst stall per child | 150 MB process | 1 GB process |
|---|---|---|
| `asyncio.create_subprocess_exec` (fork on the loop) | 45 ms | 156-165 ms |
| `spawn.start` (vfork in a worker thread) | 4.5 ms | 3.3-3.9 ms |

Over the 5 ms bar at every size, so the callers on the paths that run often moved to `core/platform/spawn.start`:
`cameras/local_webcam.py` (named by the item), `sandbox/core/process.py` (every command of a coding turn; the POSIX
shell form as `Popen(shell=True, executable=...)`, the same `[shell, "-c", command]`; Windows unchanged),
`tools/files/search.py` (ripgrep), `coding/analysis/edit_lint.py` (after every edit), `coding/analysis/diagnostics.py`,
`coding/workspace/hook_protocol.py` (around tool calls) and `coding/workspace/worktrees.py` (git).

`spawn.py` itself got three things the moved callers need:
- **wait() woken by a pidfd.** The old wait polled (2 ms doubling to 50 ms), so a child was seen ended up to 50 ms
  late. Now it waits on the child's pidfd with `loop.add_reader` (the poll stays where there is none). The conda
  Python 3.12 has no `os.pidfd_open` (measured), so the system call (434, the same number on every Linux) is made
  through ctypes. Measured with a child that writes its own end time (`sh -c "sleep 0.1; exec date"`, 15 runs):

  | exit seen after the child ended (median / max) | poll only | pidfd |
  |---|---|---|
  | asyncio loop | 39.5 / 62.7 ms | 7.9 / 18.7 ms |
  | uvloop | 34.8 / 47.8 ms | 8.2 / 34.6 ms |

  (The rest is the machine's load: the same child under `subprocess.run` showed 2-25 ms.) A cancelled wait closes
  its pidfd; a test checks no descriptor is left.
- **communicate() ignores a broken pipe** on the input, as asyncio's does (a linter that exits without reading).
- **`limit=`** is taken, as asyncio's.

Tests that replaced `asyncio.create_subprocess_exec` for these modules now replace `spawn.start`.

Left on `create_subprocess_exec` (started rarely, once per session or per long job): the persistent shells, the LSP
client, the Julia / Python sessions, llama-server, mlx, the model import, Ollama tuning, the steering worker probe,
OCR, the media tools (ffmpeg per edit, midi), the desktop tools, the forge bot, the channels, the remote transport,
the coding harness runner and app checks. Each is the same one-line change when a measure shows it.

2026-12-10 (WP-2): all of them moved, the same one-line change each (29 calls in 27 files; the shell start through
the new `spawn.start_shell`). tests/unit/core/platform/test_no_loop_fork.py now fails on any
`asyncio.create_subprocess_*` / `loop.subprocess_*` call, or a `subprocess.run` / `Popen` / `os.system` written in an
async function, outside spawn.py (its allow-list is empty and only shrinks). The start-up's own stalls were spread the
same day: the system jobs due at the first tick start 0.5 s apart (scheduler STARTUP_SPREAD_S), and the CPU-bound
warm-ups (routes first, then the turn path, the agent triggers and the Italian dictionary) run one after another with
their imports in their thread. Offline, full profile, uvloop, a 1 ms ticker over the first 8 s, 5 alternating runs:
the worst stall 257 -> 125 ms (medians), the stalls over 20 ms 955 -> 470 ms in all.

## 3. Start-up: the route walk, measured and left as it was

`warm_routes` builds FastAPI's per-router route tables in a thread at start-up. A request that arrives meanwhile
walks the routers itself on the loop's thread: it builds every router before its own and blocks on the threading lock
of the one the thread is building. A gate was written and measured (a middleware that made such a request await the
walk's end, an `asyncio.Event` set when the walk ends):

In process (a fresh `create_app()` per round, full profile, uvloop, a 1 ms ticker; the request is a late route,
`/api/system/performance`, arriving 5 ms into the walk), 5 rounds, two runs:

| | loop's worst stall (median) | the request answered after (median) |
|---|---|---|
| request walks the routers on the loop (as today) | 1071 / 1920 ms | 1097 / 1937 ms |
| request awaits the walk (gate) | 510 / 478 ms | 2768 / 2964 ms |

The walk in its thread holds the GIL in long pieces (building a route's validators), so the loop still stalls about
half as long with the gate, and every request then waits for the whole walk: the first answer after a restart came
later. That is a regression for the person waiting, so the gate was taken back (commit "Route-walk gate taken
back"); `warm_routes` stays as it was. What would help is a cheaper walk (fewer routers, or the walk before the
server accepts requests at the price of a later port), to measure on a quiet machine.

The planned staging run (start-up loop lag with the interface's first 15 requests, old tree against new) did not
start: the staging lock had four runs queued ahead and the gate it was meant to compare was already rejected in
process. "The self's first state load (70-80 ms)" and "the persons / avatar file checks" named by the item belong
to code that CarlEgid no longer has (no self, no persons): nothing of them runs at start-up here.

## How to repeat
- `python -m bench.engine_micro --repeat 5 situation_next_turn_600 situation_next_turn_896 spawn_lag_thread_1g
  spawn_lag_loop_fork_1g spawn_exit_seen_100ms`
- Start-up, in process: build `create_app()`, start `warm_routes(app)` in a thread, and on a uvloop loop with a
  1 ms ticker walk `app.router.routes` with `matches()` up to `/api/system/performance` (or await the thread first).
- After the deploy: grep the live engine log for "Event loop blocked" (read only) under a normal load.
