# P33 memory map: live check on a staging copy, and the bench under load

TODO_LIST item P33 (a visible map of the memories, engine/assistant/memory_map). Two things were left: the live check
on the Entity's real memories, and the 2000-memory bench taken again on an idle machine. Date: 2026-12-01, code at
G:001.0619.

## 1. Live check on a staging copy

**Method.** A staging copy of the data folder was made with the staging tool of the parallel wave (scripts/dev/staging.py,
not yet merged here; run from a temporary copy): the live folder was only read, the copy lives in the scratchpad
(`staging_c2b28/`). A session token for the copy's only user was written into the copy's database (never the live
one). The staging engine ran alone (`--no-interface`) on port 8783 inside the staging lock, from 06:16:38 to 06:16:54,
and was stopped afterwards. Over HTTP, with the token and without it (a guest):

- `GET /api/memory/map` (twice: cold and cached), `?q=<the acronym>`, `?types=user&kinds=concept`, `?kinds=person,place,event`;
- `GET /api/memory/{id}/records` for both memories.

The same calls were also made in process on a second copy of the database (the router mounted on a bare FastAPI app,
the user injected), to read the full answers; they match the HTTP answers.

**The memory set.** The copy holds 2 memories of 1 user, both of type `user`, both written by the extractor on
2026-11-27, both unconfirmed and with the same description (one sentence about the user's work, naming an acronym): memory A
(its content: a line copied from a document) and memory B. They come from two different chats.

**Results.**

| Check | Result |
|---|---|
| Nodes | 3, all `concept`: an acronym node and two word nodes (words of the memories' names shared by both) |
| Edges | 3 (the triangle of the three concepts, weight 2 each) |
| Memories that name nothing (`unlinked`) | 0 of 2 |
| Wrong kinds | 0 of 3. The acronym node names a group or company; the map has no organisation kind, and concept is the nearest. A person cue before the acronym ("con <acronym>") did not make it a person: the acronym rule wins, as intended |
| People / places / events | none, correctly: the texts name none |
| Filter `kinds=person,place,event` | 0 nodes, `unlinked` 2 (consistent: with that filter both memories name nothing) |
| Search `q=<the acronym>` | 200, the acronym node first |
| Records: versions | 1 each (`created` by `extractor`), as in `memory_versions` |
| Records: corrections | none (no correction, proposal, rating, learned mark or name spelling exists for them) |
| Records: link back to the chat message | **not possible for either memory: both source chats were deleted** (the copy has 3 conversations, none of them is a source). The answer is correct: `conversation.exists = false`, `message = null`, no error; the panel shows "The chat it was learned in no longer exists." |
| Records: same conversation / `[[links]]` | none |
| Guest (no token) | map: 200 with 0 memories; records of the owner's memories: 404 "Memory not found" |
| HTTP time on the staging engine (load average ~75) | map 30-97 ms, records 35-45 ms |

**Verdict.** On the real memories the map is right: no wrong kind, no memory left out, the records are correct
including the deleted-chat case, the per-user rule holds. The set is far too small to judge the rules on real use;
they are covered by the unit tests and the synthetic bench, and the check should be repeated when the Entity holds a
few dozen memories.

**Seen on the way (outside P33, not changed here):**

- The two memories are near duplicates (same description, two chats): the map makes this visible (two memories under
  the same three nodes). Memory A's content is a line copied from a document rather than a fact about the user: an
  extractor quality case, not a map one.
- The two deleted chats still have their traces (`data/traces/<conversation id>/`) and a mention in `proposals.json`.
  Whether deleting a chat should also delete its traces is a retention question for its own item.
- The corrections registry (engine/assistant/corrections/registry.py) still keeps kinds and counts only, with no link
  to a memory: a per-memory link would be a separate code item. It did not block the check (the records' corrections
  come from the memory's versions, its learned mark and the name spellings).
- The staging engine's port 8783 was briefly held by a `llama-quantize` child of another staging copy after it was
  stopped (an inherited listening socket); it went away on its own. Worth a look in the staging tool.

## 2. Bench of 2000 memories (scripts/bench/memory_map_bench.py)

**The idle re-run could not be made in this wave.** The bench waited 40 minutes (05:58 to 06:40) for a one-minute load
average under 6 on the 20-CPU machine; it never went below 60 (other agents' test suites and GPU work). So the numbers
below were taken under a heavier load than the first ones.

To read past the load, the bench now also reports the CPU time of the building thread (`build_cold_cpu_ms_median`,
`time.thread_time`), the fastest cold build (`build_cold_ms_min`), the load average (`load_average_1m`) and the CPU
count. Nothing else changed in the bench.

| Run | Load (1 min) | Cold build median (min / max) | Build CPU time | Cached answer | Search | Records | Loop stall max |
|---|---|---|---|---|---|---|---|
| First (P33, before) | ~20 | 450-580 ms | — | 9-13 ms | 3 ms | ~1 ms | 17-23 ms |
| Today, 5 rounds | 87.7 | 927 ms (— / 1890) | 602 ms | 30 ms | 2.9 ms | 1.1 ms | 48 ms |
| Today, 5 rounds | 89.6 | 1670 ms (— / 2557) | 581 ms | 11.5 ms | 5.7 ms | 3.4 ms | 41 ms |
| Today, 15 rounds | 80.7 | 690 ms (543 / 1728) | 434 ms | 87 ms | 14.6 ms | 10.1 ms | 50 ms |

Shape of the answer (same every run): 150 nodes and 400 edges shown (of 254 and 1628, the caps), 400 memories that
name nothing (the synthetic "feedback" memories, by design), 74 nodes for the search, 308 KB of JSON.

**Reading.** Wall times grow with the load and are not a measure of the code; the building thread's CPU time, 434-602
ms, is the best estimate of the idle cold build available today and agrees with the first measure (450-580 ms). The
cold build runs off the event loop and is cached by the memory-set signature, so it is paid once per change of the
memories. The loop stall (41-50 ms at load 80-90, 17-23 ms at load 20) follows the load; an idle value is still
missing.

**Still to do (seconds of CPU, no GPU):** on an idle machine (load average under ~2),

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/bench/memory_map_bench.py --json --rounds 15

and record `build_cold_ms_median`, `build_cold_cpu_ms_median`, `cached_answer_ms` and `max_loop_stall_ms` here.
