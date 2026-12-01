# One read of the chat per turn, and whole small documents (2026-12-01)

Two items of the chat_memory area: I217 M1 d (a read-only message snapshot per turn) and FEAT-6 (a collection's
switch that sends its small documents whole). Measured on this machine with the engine's Python, no GPU, no model,
no live data.

## I217 M1 d: the turn's read-only message snapshot

### The readers, counted again

TODO.md, which the item pointed to, is not in this repository, so the list of readers was rebuilt by counting. A
scripted chat turn (the characterisation harness: the real ChatRunner, a fake model) was run with
`ConversationStore.list_messages` wrapped to record its callers:

| turn | whole-chat reads before | after |
| --- | --- | --- |
| first turn ("Hi there", one answer) | 18 `list_messages` | 1 snapshot read, 0 `list_messages` |
| second turn (a tool call, its result, the answer) | 24 `list_messages` | 1 snapshot read, 0 `list_messages` |

Every `list_messages` call hit the message cache, so it did no SQL, but it copied every message of the chat. The
readers of one turn, in the order they ran:

- prepare: `_last_user_message_time`, `_record_user_message`, `_mark_turn_start`, `_begin_run`, the history event,
  `delegation.turn.from_chat`;
- context: `PersistentTranscript._last_user_id`, `playbooks.attachment_names`, `stray_turn.for_turn`;
- prompt: `PersistentTranscript._history`, four to seven times a turn, through `prepare_summary`,
  `calendar_in_window`, `recall_snapshot` and `build_messages` at every step;
- loop: `prompting._recent_chat`, `echo_guard.last_visible_answer`, `single_reply.replace_earlier` (once per step);
- after the turn: `correction_learner.after_turn`, `user_actions.after_turn`, `PersistentTranscript._history`.

Read-only readers on paths the scripted turn does not take were switched too: `situation._messages` (the PERF1
situation model, in a thread), `turn_context._document_query`, the routing and effort readers of `preparation.py`,
`_previous_answer`, the `post_turn` attachers (sources, evidence, plan card, preview, the window check), the
`streaming` notification, `continuity.mid_conversation`, `readings_note`, `kin_names` and `followups`. In all, 34
call sites in 21 files were switched.

The readers below stay on `list_messages` because they run outside a chat turn, or because they change what they
read, or because they were not audited:
`auto_resume`, `turn_journal`, `trajectory_labels`, `review.coordinator`, `recipes.runner`, `harness_delegation`,
`research_plan`, `research_turn`, `arena_turn`, `compaction`, `chat_links`, `attention`, `side_question`,
`debug_mode.sessions`, `memory.workflow_recording`, `memory.proposals`, `domains.framework.on_demand` and
`domains.framework.checks`. Two methods of `PersistentTranscript` also stay on it: `_last_messages`, which already
reads two rows, and `drop_last_assistant`, which deletes.

### What was built

- **`engine/storage/conversation_store/views.py`.** `message_view(chat, previous)` returns the visible messages as
  a tuple of `FrozenMessage`. A `FrozenMessage` is a dict that refuses every change, and its lists and dicts are
  frozen too. The store's message cache now keeps the messages frozen, so a view is a tuple of the cached messages
  themselves and copies nothing.
  - Given the previous view, nothing is read when the chat has not changed.
  - When the chat changed only by appends, only the appended tail is added.
  - Any other write (an edit, a deletion, statistics, an attachment) drops the cache entry, so the next view reads
    the chat again. A reader never sees an outdated chat.
  - `list_messages` keeps its contract: it hands out changeable copies.
- **`engine/storage/conversation_store/turn_snapshot.py`.** `ChatRunner._run_phases` opens one `TurnMessages` per
  turn, bound to a ContextVar. Tasks and `asyncio.to_thread` workers inherit the context.
  - `chat_messages(services, chat_id)` returns the snapshot for the turn's own chat.
  - For anything else it falls back to `list_messages`: another chat, a background job, or a test fake without
    views.
  - The snapshot lives in the storage layer so that agents, memory and domains may all import it, as the layers
    contract requires.
- **`PersistentTranscript._history`.** A message with attachments is handed to the context builder as a changeable
  copy (`thaw`). The builder saves an image's description on the attachment it converts, and the summary of the
  messages left out reads that description. A test pins this behaviour.
- **Checks.**
  - The agents, storage and knowledge suites were run with every refused change logged.
  - No reader tried to change a frozen message, apart from the test that does it on purpose.
  - Without the copy in `_history`, `test_conversion_from_the_cut_is_identical_to_a_full_conversion` caught the
    builder's write.

### Measured (bench/engine_micro, medians of 15, three runs each)

`turn_reads_896_*` replays one turn's reads on an 896-message chat:

1. 19 whole-chat reads.
2. The user message, a tool call, its result and the answer appended between the reads.
3. The appended messages deleted at the end, so the next run starts cold. This is the worst case: the first read of
   every run is an SQL read.

`turn_writes_896` makes the same writes with no read, as the control.

| case | before (list_messages) | after (snapshot) |
| --- | --- | --- |
| turn_reads_896 | 28.4, 34.5, 41.0 ms (outliers: 67.6, 146 ms) | 12.2, 12.9, 13.0 ms (one 25.6 ms) |
| turn_writes_896 (control) | 0.8 - 1.3 ms | same |
| list_messages_1000 | 1.08 - 1.19 ms (HEAD) | 0.95 - 1.16 ms (unchanged contract and cost) |
| situation_next_turn_600 | 0.75 - 1.16 s (HEAD) | 0.75 - 0.86 s (it reads through a fake store: no change expected) |

- **Read time.** The reads of one 896-message turn fall from about 30-40 ms to about 12 ms. Almost all of the 12 ms
  is the single cold SQL read. When the cache is warm (the chat was already open), the first read is a tuple of the
  cached messages.
- **Load.** The machine was loaded by two parallel test runs. The outliers are on the before side.
- **Test.** `tests/unit/storage/test_turn_message_snapshot.py` checks that a scripted two-turn chat reads its chat
  once per turn, with the limit set at two. The readers made 18 and 24 calls to the snapshot.
- **Not changed.** Start-up does not touch these paths. The cache holds the same number of dicts, now FrozenMessage.

### Left

- **Situation model.** It still builds the whole chat once a turn (PERF1, item 78). It now receives the snapshot,
  so it no longer copies the messages, but its own per-message cache (item 78, step 2) remains to be done.
- **Unaudited readers.** The readers listed above that were not switched, if a later measurement shows they matter.

## FEAT-6: whole small documents per collection

### What was built

- **The switch.** Each collection has `whole_small_documents` (off by default) and `whole_document_limit` (characters
  per document; empty means `knowledge.whole_small_document_chars`, 6,000). They are added by knowledge-index
  migration step 2.
  - The step is idempotent.
  - An older engine reads the rows unchanged, with two more keys it never uses.
  - The step is recorded in `tests/support/store_schema_versions.json`.
- **The turn.** When the chat's collection has the switch on, the automatic document context receives
  `whole_document.small_documents`, and each whole document replaces its passages:
  - every document of the collection up to the limit, sent whole;
  - the documents the turn's search found come first, with their score;
  - then the others, shortest first;
  - at most 8 documents and `knowledge.whole_documents_total_chars` (24,000) together;
  - after that, the turn's context budget decides, and a document it shortens is labelled "whole document,
    shortened".
- **Message length.** A whole document is never cut at 900 characters as an excerpt is. A short message ("thanks")
  still gets the whole documents. The passage search keeps its three-word minimum.
- **Scope.** Only the collection's own folders are used. A file the collection leaves out never reaches its members,
  while the owner still sees it. A shared project's folder chat does not use the switch.
- **Settings.** The collection editor shows the switch and the limit. The PATCH route and the contract carry both
  fields. The three new strings are translated in the 10 catalogs.

### Measured

`small_documents` was run on a collection of 2,000 files with 5,600 chunks, 10% of the files small (a synthetic
index):

- **First turn after a change to the folders:** 88.6 ms. The query reads every chunk of the scope, in a worker
  thread. The database lock is held 85 ms, once.
- **Following turns:** 0.50 ms median, 1.28 ms max. The candidates are kept until `files_signature` changes, that
  is, until a file of the folders is indexed, re-indexed or removed.
- **With the switch off:** the turn's cost is unchanged. A short message in a chat with a collection now makes three
  small SQL reads (the scope, `has_sources`, the collection) before it finds the switch off.

### Left for the owner

Try it on a real collection. In Documents, open a collection, tick "Send small documents whole" and set the limit,
then ask about one of its short documents in a chat on that collection. The answer should cite "(whole document)".
