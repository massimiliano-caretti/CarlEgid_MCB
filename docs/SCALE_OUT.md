# Scale-out readiness (I217 M7): design

Status 2026-10-26: design and interfaces only. CarlEgid runs as **one worker** and stays so until a measured need
says otherwise: on one GPU, more parallel model requests make every request slower (OLLAMA_NUM_PARALLEL x context in
VRAM), and one process serves a household easily. This page says what a second worker would need, so the step is
known and small when it comes. The five seams are named in [engine/core/scale_out.py](../engine/core/scale_out.py);
[tests/unit/core/test_scale_out.py](../tests/unit/core/test_scale_out.py) keeps today's classes conforming to them.

## 1. Where the state lives today

| Seam (protocol) | Today's class | State | Persisted |
|---|---|---|---|
| `TurnRegistry` | `ChatRunner` (engine/agents/chat/runner.py, streaming.py) | `_active` turn tasks, `_broadcasts`, `_turn_users`, `_inboxes`, the turn `Semaphore` (`server.max_parallel_turns`), the chats waiting for a slot | the turn text in `turn_journal` and `messages`; the task state in the task store |
| `TurnEvents` | `TurnBroadcast` (engine/agents/runs/turn_broadcast.py) | subscriber and observer queues, the replay copy (<= 4 MB), the text coalescing timer | no (the journal keeps the text) |
| `PermissionBroker` | `PermissionManager` (engine/security/permissions/permission_manager.py) | `_pending` requests holding an `asyncio.Future`, `_unanswered`, the grants of chats, scopes and full access | no |
| `JobScheduler` | `SchedulerService` (engine/assistant/scheduler/scheduler_service.py) and `BatchJobRunner` | system jobs and their single-flight task, `running` jobs, the batch runner's `_busy` | user tasks (`scheduled_tasks`), notifications, batch jobs and their files |
| `ModelAdmission` | `ModelQueue` (engine/llm/catalogue/model_queue.py) | an `asyncio.Condition`, the active and waiting tickets | no |

`ask_user` needs no broker: it ends the turn and the user's next message is the answer.

## 2. What breaks with two workers today

1. **A turn is visible only where it runs.** `is_busy`, `chat-active`, Stop (`task.cancel()`), interjections and the
   stream reconnection (`resume_stream`) look at in-process objects; a request landing on the other worker sees an
   idle chat.
2. **A permission answer must reach the worker of the turn**: the waiting `Future` lives there.
3. **Every due task and system job would run once per worker**: `TaskStore.due()` is a plain SELECT, the only guard
   against a second run is the in-memory `running` dict.
4. **Start-up recovery would harm the other worker.** `recover_interrupted_work` marks every journal row not live in
   *this* process as interrupted, and `BatchJobRunner.__init__` resets every running batch file to pending.
5. **The limits are per process**: `max_parallel_turns`, `max_turns_per_user`, the model queue.

## 3. The plan, in steps (each only when a measured need asks for it)

**Step 0 (done 2026-10-26).** The seams named as protocols with the methods the engine calls today; a conformance
test.

**Step 1: several workers on one host, chats pinned to a worker.** The cheapest correct design keeps the hard
in-memory parts (the turn, its stream, its permission futures) where they are and moves only the coordination:

- a front router (the interface server or a small proxy) sends every request of a chat (turn, stream, Stop,
  interjection, permission answer) to the worker that owns the chat: owner = the worker holding the chat's lease;
- a `workers` table in SQLite: worker id, heartbeat, lease expiry; a lease of a chat is taken at the turn's start;
- `turn_journal` rows carry the worker id: start-up recovery marks as interrupted only the rows of workers whose
  lease expired (this fixes break 4 for turns);
- task claims: `UPDATE scheduled_tasks SET claimed_by = ?, claimed_until = ? WHERE id = ? AND (claimed_by IS NULL
  OR claimed_until < now)`, the run only when one row changed; the same claim for the next batch job, and batch
  recovery only for expired claims (breaks 3 and 4);
- system jobs run on one elected worker: the one holding the `scheduler` lease;
- `chat-active` and the per-user limit read the live rows of the journal (all workers) instead of `_turn_users`.

`ModelAdmission` stays per GPU host on purpose: residency and the GPU are local facts.

**Step 2: several machines.** Only if several machines must write: PostgreSQL (with pgvector for the indexes) in
place of the SQLite stores, and a broker (NATS or Redis) for `TurnEvents` (any node can serve a stream) and for
permission answers routed to the node of the turn. The protocols of step 0 are the boundary: a second implementation
of each, chosen by configuration, the in-memory one kept for the single worker.

## 4. What is not planned

- More workers on one GPU to "go faster": measured, parallel requests on one GPU raise every request's latency.
- A broker or PostgreSQL for a single machine: SQLite with claims and leases covers one host.
- Changing the single-worker code paths before step 1 is needed: the conformance test keeps the seams from drifting
  meanwhile.
