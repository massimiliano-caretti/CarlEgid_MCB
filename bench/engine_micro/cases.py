"""The micro-benchmark cases (bench/engine_micro): each builds its input once, then `run()` is timed."""

from __future__ import annotations

import json
import random
import statistics
import tempfile
import time
from pathlib import Path
from typing import Callable

SEED = 7
WORDS = ("the", "model", "answer", "turn", "memory", "context", "garden", "music", "river", "window", "light",
         "question", "because", "tomorrow", "project", "careful", "simple", "result", "evening", "letter")


def _text(chars: int, seed: int = SEED) -> str:
    rng = random.Random(seed)
    words: list[str] = []
    while sum(len(w) + 1 for w in words) < chars:
        words.append(rng.choice(WORDS))
    return " ".join(words)[:chars]


# --------------------------------------------------------------------------- #
# The cases: name -> (setup returning the timed callable)
# --------------------------------------------------------------------------- #

def echo_guard_6000() -> Callable[[], object]:
    """Two near-identical 6000-char answers (the worst case measured: up to 416 ms on the event loop)."""
    from engine.agents.loop.echo_guard import similarity

    first = _text(6000)
    second = first[:3000] + " and " + first[3000:]
    return lambda: similarity(first, second)


def echo_guard_1500() -> Callable[[], object]:
    from engine.agents.loop.echo_guard import similarity

    first = _text(1500)
    second = first[:700] + " also " + first[700:]
    return lambda: similarity(first, second)


def echo_guard_different_6000() -> Callable[[], object]:
    """Two DIFFERENT 6000-char answers in the same words (every long turn: quick_ratio passes; I218 P1-3 bound)."""
    from engine.agents.loop.echo_guard import similarity

    first, second = _text(6000, 1), _text(6000, 2)
    return lambda: similarity(first, second)


def archive_bm25_1000() -> Callable[[], object]:
    """The chat archive of a long chat: 1000 chunks of ~1.5 KB indexed, then one search (done every turn today)."""
    from engine.agents.virtual_context.index import Bm25Index, tokenize

    chunks = [_text(1500, seed=i) for i in range(1000)]
    query = tokenize("the garden project tomorrow evening")

    def run():
        index = Bm25Index()
        for number, chunk in enumerate(chunks):
            index.add(number, chunk)
        return index.search(query)
    return run


def embedding_matrix_2000() -> Callable[[], object]:
    """The memories' embedding matrix built from 2000 JSON vectors of 768 dimensions (after every write today)."""
    from engine.memory.vector_cache import EmbeddingMatrixCache

    rng = random.Random(SEED)
    rows = [{"rowid": i + 1, "id": f"m{i}", "embedding": json.dumps([rng.uniform(-1, 1) for _ in range(768)])}
            for i in range(2000)]

    class Rows:                                   # the two queries the cache sends, answered from memory
        generation = 0

        def query(self, sql, params=()):
            return [(len(rows), float(len(rows)))] if sql.lstrip().upper().startswith("SELECT COUNT") else rows

    cache = EmbeddingMatrixCache(Rows(), "memories")
    vector = [0.1] * 768

    def run():
        cache.invalidate()
        return cache.scores(None, vector)
    return run


def list_messages_1000() -> Callable[[], object]:
    """list_messages of a 1000-message chat (called many times a turn today)."""
    from engine.storage.conversation_store import ConversationStore
    from engine.storage.database import Database

    folder = Path(tempfile.mkdtemp(prefix="carlegid-micro-"))
    store = ConversationStore(Database(folder / "carlegid.db"))
    chat = store.create_conversation(model="m")
    for number in range(1000):
        store.add_message(chat["id"], "user" if number % 2 == 0 else "assistant", _text(600, seed=number))
    return lambda: store.list_messages(chat["id"])


# I217 M1 d: the reads of the chat in one turn (the readers counted in a scripted turn, 2026-12-01: 19 whole-chat
# reads, with the user message, a tool call, its result and the answer appended between them)
TURN_READS = (2, "user", 9, "assistant", "tool", 4, "assistant", 4)


def _turn_reads_896(snapshot: bool | None) -> Callable[[], object]:
    from engine.storage.conversation_store import ConversationStore, turn_snapshot
    from engine.storage.database import Database

    folder = Path(tempfile.mkdtemp(prefix="carlegid-micro-"))
    store = ConversationStore(Database(folder / "carlegid.db"))
    chat = store.create_conversation(model="m")["id"]
    for number in range(896):
        store.add_message(chat, ("user", "assistant", "tool")[number % 3], _text(300, seed=number),
                          attachments=[{"id": f"a{number}", "kind": "file", "name": "notes.txt"}] if number % 9 == 0
                          else None)

    def run():
        reader, token = turn_snapshot.begin(store, chat) if snapshot else (None, None)
        read = reader.messages if reader is not None else (lambda: store.list_messages(chat))
        read = read if snapshot is not None else (lambda: None)            # None: the writes alone (the control)
        first_added = None
        for step in TURN_READS:
            if isinstance(step, int):
                for _ in range(step):
                    read()
            else:
                added = store.add_message(chat, step, "a message of the turn")
                first_added = first_added or added["id"]
        turn_snapshot.end(token)
        store.delete_messages_from(chat, first_added)              # the next run starts from the same chat
    return run


def turn_reads_896_list() -> Callable[[], object]:
    """The 19 whole-chat reads of one turn of an 896-message chat as list_messages (a copy of every message each)."""
    return _turn_reads_896(False)


def turn_reads_896_snapshot() -> Callable[[], object]:
    """The same turn through the turn's read-only snapshot (one read, then only the appended messages)."""
    return _turn_reads_896(True)


def turn_writes_896() -> Callable[[], object]:
    """The control of the two above: the same turn's writes with no read (subtract it from both)."""
    return _turn_reads_896(None)


def dense_order_500k() -> Callable[[], object]:
    """The 50 best of 500k dense scores (the knowledge search's candidate step; the port dense_order)."""
    import numpy as np

    from engine.knowledge.index_search import dense_order

    scores = np.random.default_rng(SEED).random(500_000, dtype=np.float32)
    return lambda: dense_order(scores, 50)


# R29 (irony from theory): the turn's added reading, worst case (every cache cleared: a new turn whose
# earlier lines were never read; live, the chat's earlier lines stay cached from the turns before)
IRONIC = ("Doveva essere una passeggiata, mi avevi detto che il trasloco sarebbe finito per pranzo. Invece il furgone "
          "è in ritardo di nuovo, piove e ho perso le chiavi del magazzino. Che bello, proprio una giornata perfetta. "
          "«Sarà una passeggiata», dicevi. Vabbè, procedi pure con la prenotazione del furgone per domani?")


def _irony_caches_cleared() -> None:
    from engine.domains.everyday.presence import irony_context

    for cached in (irony_context.stems, irony_context.forecast, irony_context._outcome, irony_context._bad_in,
                   irony_context._bad_at):
        cached.cache_clear()


def irony_fixed_turn() -> Callable[[], object]:
    """BEFORE R29: the fixed irony phrases of the message (pragmatics.analyse, R15.10)."""
    from engine.domains.everyday.presence import pragmatics

    return lambda: pragmatics.analyse(IRONIC)


def irony_context_turn() -> Callable[[], object]:
    """AFTER R29.1-R29.4: the one reading of a ~400-char message with 12 earlier messages and 8 of today's diary."""
    from engine.domains.everyday.presence import irony_context, pragmatics

    rng = random.Random(SEED)
    earlier = [("user" if i % 2 == 0 else "assistant", _text(rng.randint(80, 400), seed=i)) for i in range(20)]
    earlier[4] = ("user", "Domani il trasloco, sarà una passeggiata, vedrai che finiamo per pranzo.")
    day = [_text(200, seed=100 + i) for i in range(8)]

    def run():
        _irony_caches_cleared()
        return irony_context.revise(pragmatics.analyse(IRONIC), irony_context.reading(IRONIC, earlier, day))
    return run


# PERF1 (the event-loop stalls of 13-15 November): a long personal chat read at every turn, a child program started
FACT_LINES = ("Il mio appuntamento dal dentista è alle 15:00.", "Calendario: appuntamento dentista spostato alle 16:00",
              "La farmacia di via Roma è aperta oggi.", "Farmacia via Roma: chiusa per inventario",
              "My train to Milan is at 9:15.", "Train to Milan delayed, now departs 10:05",
              "Ti prometto che domani controllo il preventivo del tetto.", "Ho finito il capitolo sulla cattedrale?")


def _personal_chat(count: int, roles: tuple[str, ...] = ("user", "assistant", "tool")) -> list[dict]:
    """A personal chat, its roles in turn (short messages of the person, as live: 77 characters on average), one
    message in five with a fact, a promise or a question."""
    rng = random.Random(SEED)
    chat = []
    for index in range(count):
        role = roles[index % len(roles)]
        text = _text(rng.randint(30, 150) if role == "user" else rng.randint(60, 600), seed=index) + "."
        chat.append({"id": f"m{index}", "seq": index + 1, "role": role,
                     "content": f"{rng.choice(FACT_LINES)} {text}" if index % 5 == 0 else text,
                     "created_at": f"2026-11-14T{8 + index // 60 % 14:02d}:{index % 60:02d}:00+01:00"})
    return chat


def _next_turns(chat: list[dict], first: int, step: int, read: Callable[[list[dict]], object],
                clear: Callable[[], None]) -> Callable[[], object]:
    """Each call reads the chat `step` messages longer than the call before (a new turn: the earlier ones cached);
    the untimed warm-up call of run_all is the first turn. Past the end it starts again from a cold cache."""
    state = {"end": first}

    def run():
        if state["end"] + step > len(chat):
            clear()
            state["end"] = first
            read(chat[:first])
        state["end"] += step
        return read(chat[:state["end"]])
    clear()
    read(chat[:first])
    return run


def situation_next_turn_600() -> Callable[[], object]:
    """for_turn of a 600-message chat a turn later (the previous turn's block cached, PERF1: made twice before)."""
    return _situation_next_turn(600)


def situation_next_turn_896() -> Callable[[], object]:
    """The same at 896 messages (the live chat of PERF1: 230 ms a turn there, in a thread, before the reading cache)."""
    return _situation_next_turn(896)


def _situation_next_turn(size: int) -> Callable[[], object]:
    from types import SimpleNamespace

    from engine.agents.virtual_context import situation

    chat = _personal_chat(size + 400, ("user", "assistant"))
    services = SimpleNamespace(settings=SimpleNamespace(virtual_context=SimpleNamespace(situation_model=True)),
                               conversations=SimpleNamespace(list_messages=None))
    owner = SimpleNamespace(restricted=False)

    def read(messages):
        services.conversations.list_messages = lambda conversation: messages
        return situation.for_turn(services, owner, "bench", False, False)
    return _next_turns(chat, size - 1, 2, read, situation.clear_caches)


def _spawn_once(start) -> None:
    import asyncio
    import shutil
    import subprocess
    import sys

    try:
        import uvloop
        runner = uvloop.run
    except ImportError:
        runner = asyncio.run
    program = [shutil.which("true")] if shutil.which("true") else [sys.executable, "-c", ""]

    async def once():
        child = await start(*program, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)
        await child.communicate()
    runner(once())


def spawn_child_thread() -> Callable[[], object]:
    """A child started and awaited the cameras' way (core/platform/spawn.start: vfork in a worker thread)."""
    from engine.core.platform import spawn

    return lambda: _spawn_once(spawn.start)


def spawn_child_loop_fork() -> Callable[[], object]:
    """BEFORE PERF1: asyncio.create_subprocess_exec (uvloop forks on the loop: the time grows with the process)."""
    import asyncio

    return lambda: _spawn_once(asyncio.create_subprocess_exec)


class Measured(float):
    """A case's own measure (seconds), reported instead of the wall time of its call (run_all)."""


BALLAST_MB = 1024                    # the engine's size under load (0.3-2 GB measured live): page tables to copy


def _spawn_lag(start) -> Callable[[], object]:
    """The longest event-loop stall (a 1 ms ticker) while one child is started and read, at BALLAST_MB of process."""
    import asyncio
    import shutil
    import subprocess
    import sys

    try:
        import uvloop
        runner = uvloop.run
    except ImportError:
        runner = asyncio.run
    ballast = bytearray(BALLAST_MB * 1024 * 1024)
    ballast[::4096] = b"\1" * len(range(0, len(ballast), 4096))         # every page touched: really mapped
    program = [shutil.which("true")] if shutil.which("true") else [sys.executable, "-c", ""]

    async def once() -> float:
        worst, ticking = 0.0, True

        async def ticker():
            nonlocal worst
            last = time.perf_counter()
            while ticking:
                await asyncio.sleep(0.001)
                now = time.perf_counter()
                worst, last = max(worst, now - last - 0.001), now
        task = asyncio.create_task(ticker())
        await asyncio.sleep(0.01)
        child = await start(*program, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            start_new_session=True)
        await child.communicate()
        ticking = False
        await task
        return worst

    def run():
        assert ballast[4096] == 1
        return Measured(runner(once()))
    return run


def spawn_exit_seen_100ms() -> Callable[[], object]:
    """How late spawn.start's wait() sees a 100 ms child end (its start, its wait, minus the 100 ms it sleeps)."""
    import asyncio
    import shutil

    from engine.core.platform import spawn

    program = [shutil.which("sleep") or "sleep", "0.1"]

    async def once() -> float:
        child = await spawn.start(*program)
        started = time.perf_counter()
        await child.wait()
        return time.perf_counter() - started - 0.1

    return lambda: Measured(max(0.0, asyncio.run(once())))


def spawn_lag_thread_1g() -> Callable[[], object]:
    """The loop's worst stall while a child starts the spawn.start way (vfork in a worker thread), 1 GB process."""
    from engine.core.platform import spawn

    return _spawn_lag(spawn.start)


def spawn_lag_loop_fork_1g() -> Callable[[], object]:
    """The same with asyncio.create_subprocess_exec (uvloop forks on the loop's thread)."""
    import asyncio

    return _spawn_lag(asyncio.create_subprocess_exec)


CASES: dict[str, Callable[[], Callable[[], object]]] = {
    "echo_guard_1500": echo_guard_1500, "echo_guard_6000": echo_guard_6000,
    "echo_guard_different_6000": echo_guard_different_6000, "archive_bm25_1000": archive_bm25_1000,
    "embedding_matrix_2000": embedding_matrix_2000, "list_messages_1000": list_messages_1000,
    "turn_reads_896_list": turn_reads_896_list, "turn_reads_896_snapshot": turn_reads_896_snapshot,
    "turn_writes_896": turn_writes_896,
    "dense_order_500k": dense_order_500k,
    "irony_fixed_turn": irony_fixed_turn, "irony_context_turn": irony_context_turn,
    "situation_next_turn_600": situation_next_turn_600, "situation_next_turn_896": situation_next_turn_896,
    "spawn_child_thread": spawn_child_thread, "spawn_child_loop_fork": spawn_child_loop_fork,
    "spawn_lag_thread_1g": spawn_lag_thread_1g, "spawn_lag_loop_fork_1g": spawn_lag_loop_fork_1g,
    "spawn_exit_seen_100ms": spawn_exit_seen_100ms}


def _more_cases() -> None:
    from bench.engine_micro import data_builder_cases, football_cases   # football, UNS-5

    CASES.update(football_cases.CASES)
    CASES.update(data_builder_cases.CASES)


_more_cases()


# --------------------------------------------------------------------------- #
# Running
# --------------------------------------------------------------------------- #

def run_all(repeat: int = 5, names: list[str] | None = None) -> dict[str, float]:
    """{case: median seconds of `repeat` timed runs} (one untimed warm-up run first)."""
    results = {}
    for name in names or list(CASES):
        timed = CASES[name]()
        timed()
        samples = []
        for _ in range(repeat):
            start = time.perf_counter()
            value = timed()
            samples.append(value if isinstance(value, Measured) else time.perf_counter() - start)
        results[name] = round(statistics.median(samples), 5)
    return results
