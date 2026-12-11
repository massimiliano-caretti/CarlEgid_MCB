"""
Cost of the memory map (engine/assistant/memory_map, TODO_LIST P33) on a synthetic set of memories: no model, no
network, a temporary database. Measures the cold build of the index (read + rules + nodes), a cached answer, answers
with a search and with filters, a memory's records, and the longest event-loop stall while the map is built and
answered the way the route does it (asyncio.to_thread), every build cold (the cache cleared each time).

The cold build is reported as wall time and as the CPU time of the building thread (time.thread_time): on a busy
machine the wall time grows with the other processes, the CPU time much less, so it is the closer estimate of the
idle cost. The load average of the machine when the bench ran is in the answer ("load_average_1m", null where the
system has none).

    python scripts/bench/memory_map_bench.py [--memories 2000] [--rounds 5] [--json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.assistant.memory_map import index as memory_index  # noqa: E402
from engine.assistant.memory_map.records import memory_records  # noqa: E402
from engine.memory.long_term_memory.history import MemoryHistory  # noqa: E402
from engine.storage.database import Database  # noqa: E402

PEOPLE = ("Giulia", "Marco", "Anna Rossi", "Paola", "Luca", "Sofia", "Matteo", "Elena", "Davide", "Chiara")
ROLES = ("sister", "brother", "mother", "father", "boss", "colleague", "friend", "wife")
PLACES = ("Bristol", "Turin", "Rome", "Milan", "London", "Paris", "Berlin", "Naples", "Florence", "Oxford")
TOPICS = ("Linux", "Python", "FTIR", "jazz", "chess", "running", "photography", "cooking", "astronomy", "Rust",
          "football", "piano", "hiking", "CarlEgid", "Docker")
EVENTS = ("trip", "birthday", "meeting", "concert", "exam", "wedding")
MONTHS = ("January", "March", "May", "July", "October", "December")
STALL_TICK_S = 0.005
USER = "bench-user"


def _memory(rng: random.Random, number: int) -> tuple:
    person, place, topic = rng.choice(PEOPLE), rng.choice(PLACES), rng.choice(TOPICS)
    shape = number % 5
    if shape == 0:
        name, text = f"user-{rng.choice(ROLES)}-{person.split()[0].lower()}", \
            f"The user's {rng.choice(ROLES)} {person} lives in {place} and likes {topic}."
    elif shape == 1:
        event = rng.choice(EVENTS)
        name, text = f"user-{event}-plan-{number}", \
            f"User has a {event} in {place} on {rng.randint(1, 28)} {rng.choice(MONTHS)} with {person}."
    elif shape == 2:
        name, text = f"user-interest-{topic.lower()}", f"Interested in {topic}; uses it with {person} at work."
    elif shape == 3:
        name, text = f"project-{topic.lower()}-notes-{number}", \
            f"Project notes on {topic} and {rng.choice(TOPICS)} for the {place} office. Why: asked on 2026-10-{number % 28 + 1:02d}."
    else:
        name, text = f"feedback-style-{number}", "Always answer briefly and cite sources. How to apply: every reply."
    kind = ("user", "user", "user", "project", "feedback")[shape]
    created = f"2026-{rng.randint(1, 11):02d}-{rng.randint(1, 28):02d}T10:00:00"
    return (f"m{number}", f"{name}-{number}", kind, text[:60], text, f"c{number % 50}", USER, created, created, 1)


def _database(folder: Path, memories: int) -> Database:
    database = Database(folder / "bench.sqlite3")
    rng = random.Random(33)
    with database.transaction() as conn:
        for number in range(50):
            conn.execute("INSERT INTO conversations (id, title, user_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                         (f"c{number}", f"Chat {number}", USER, "2026-01-01T00:00:00", "2026-01-01T00:00:00"))
            conn.execute("INSERT INTO messages (id, conversation_id, role, content, created_at) VALUES (?, ?, ?, ?, ?)",
                         (f"msg{number}", f"c{number}", "user", "Remember this, please.", "2026-01-01T00:00:00"))
        conn.executemany("""INSERT INTO memories (id, name, type, description, content, source_conversation_id, user_id,
                                                  created_at, updated_at, confirmed) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                         [_memory(rng, number) for number in range(memories)])
    return database


class _LongTerm:
    """The two reads records.py needs of LongTermMemory (no embeddings, no mirror)."""

    def __init__(self, database: Database):
        self.database = database
        self.history = MemoryHistory(database)

    def get(self, memory_id: str):
        rows = self.database.query("SELECT * FROM memories WHERE id = ?", (memory_id,))
        return dict(rows[0]) if rows else None

    def get_by_name(self, name: str, user_id):
        return None


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


def measure(memories: int, rounds: int) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        database = _database(Path(tmp), memories)
        builds, cpu = [], []
        for _ in range(rounds):
            memory_index.clear_cache()
            started, started_cpu = time.perf_counter(), time.thread_time()
            index = memory_index.index_for(database, USER)
            builds.append(time.perf_counter() - started)
            cpu.append(time.thread_time() - started_cpu)
        started = time.perf_counter()
        whole = memory_index.view(memory_index.index_for(database, USER))
        cached = time.perf_counter() - started
        started = time.perf_counter()
        searched = memory_index.view(index, query="giulia")
        search = time.perf_counter() - started
        started = time.perf_counter()
        memory_index.view(index, types=("user",), kinds=("person", "place"))
        filtered = time.perf_counter() - started
        started = time.perf_counter()
        memory_records(_LongTerm(database), "m1", USER, index)
        records = time.perf_counter() - started
        stall = asyncio.run(_stall(database, rounds))
        size = len(json.dumps(whole))
        return {"memories": memories, "build_cold_ms_median": _ms(statistics.median(builds)),
                "build_cold_ms_min": _ms(min(builds)), "build_cold_ms_max": _ms(max(builds)),
                "build_cold_cpu_ms_median": _ms(statistics.median(cpu)), "rules_ms": index.build_ms, "cached_answer_ms": _ms(cached),
                "search_answer_ms": _ms(search), "filtered_answer_ms": _ms(filtered), "records_ms": _ms(records),
                "nodes": len(whole["nodes"]), "edges": len(whole["edges"]), "totals": whole["totals"],
                "search_nodes": len(searched["nodes"]), "answer_kb": round(size / 1024, 1),
                "max_loop_stall_ms": _ms(stall), "load_average_1m": _load_average(), "cpus": os.cpu_count()}


def _load_average() -> float | None:
    """The 1-minute load average; None where the system has none (Windows)."""
    try:
        return round(os.getloadavg()[0], 1)
    except (AttributeError, OSError):
        return None


async def _stall(database: Database, rounds: int) -> float:
    """The longest gap between the ticks of a 5 ms ticker while cold builds and answers run off the loop."""
    worst, running = 0.0, True

    async def ticker() -> None:
        nonlocal worst
        last = time.perf_counter()
        while running:
            await asyncio.sleep(STALL_TICK_S)
            now = time.perf_counter()
            worst = max(worst, now - last - STALL_TICK_S)
            last = now

    task = asyncio.create_task(ticker())
    for _ in range(rounds):
        memory_index.clear_cache()
        await memory_index.memory_map(database, USER)
        await memory_index.memory_map(database, USER, query="turin")
    running = False
    await task
    return worst


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--memories", type=int, default=2000)
    parser.add_argument("--rounds", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    print(json.dumps(measure(options.memories, options.rounds), indent=None if options.json else 1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
