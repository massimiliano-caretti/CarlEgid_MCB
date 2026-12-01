"""
Cost of the LLM Wiki (engine/assistant/llm_wiki, TODO_LIST LW1) on a synthetic wiki: no model, no network, a
temporary folder. Measures building N pages (with sources, [[links]] and Facts lines, some contradicting), the cold
load of the wiki from disk, one more write / one rewrite on the full wiki, searches (median and p95), the full
check, the wiki's own share of a rebuild from the sources (plan + prompt + the new revision, an instant fake model:
the model's time is not the wiki's), and the longest event-loop stall while the same work runs the way the tools
run it (asyncio.to_thread).

    python scripts/bench/llm_wiki_bench.py [--pages 2000] [--searches 200] [--json]
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.assistant.llm_wiki import check, rebuild  # noqa: E402
from engine.assistant.llm_wiki.store import Wiki  # noqa: E402

WORDS = ("river mountain theory species island evolution energy market protein language climate orbit fossil "
         "engine bridge poetry glacier vaccine algorithm empire harbour comet mineral treaty").split()
STALL_TICK_S = 0.005


# --------------------------------------------------------------------------- #
# The synthetic wiki
# --------------------------------------------------------------------------- #

def _body(rng: random.Random, number: int, pages: int) -> str:
    links = " ".join(f"[[Topic {rng.randrange(pages)}]]" for _ in range(4))
    prose = " ".join(rng.choice(WORDS) for _ in range(220))
    year = 1800 + (number % 500) % 200 + (1 if number % 97 == 0 else 0)    # the subject's year; every 97th page off by one
    return (f"Topic {number} is about {rng.choice(WORDS)} and {rng.choice(WORDS)}. {prose}\n\nSee {links}.\n\n"
            f"## Facts\n- [[Subject {number % 500}]] founded: {year}\n")


def build(root: Path, pages: int, seed: int = 7) -> tuple[Wiki, float]:
    rng = random.Random(seed)
    wiki = Wiki(root)
    started = time.perf_counter()
    for number in range(pages // 10 + 1):
        wiki.add_source(f"Source {number}", " ".join(rng.choice(WORDS) for _ in range(400)), by="bench")
    for number in range(pages):
        wiki.write_page(f"Topic {number}", _body(rng, number, pages), "concept", [f"source-{number // 10}"],
                        model="bench-model", by="bench")
    return wiki, time.perf_counter() - started


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 2)


# --------------------------------------------------------------------------- #
# The measures
# --------------------------------------------------------------------------- #

def measure(pages: int, searches: int) -> dict:
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "wiki"
        wiki, built = build(root, pages)
        started = time.perf_counter()
        cold = Wiki(root)
        cold.load()
        load = time.perf_counter() - started
        rng = random.Random(3)
        times = []
        for _ in range(searches):
            query = " ".join(rng.choice(WORDS) for _ in range(3))
            started = time.perf_counter()
            cold.search(query, 8)
            times.append(time.perf_counter() - started)
        started = time.perf_counter()
        cold.write_page("One more", "A new page about [[Topic 1]] and river energy.", "concept", ["source-0"])
        write_new = time.perf_counter() - started
        started = time.perf_counter()
        cold.write_page("Topic 5", "Rewritten about glacier comet.", "concept", ["source-0"])
        rewrite = time.perf_counter() - started
        started = time.perf_counter()
        report = check.run(cold)
        checked = time.perf_counter() - started
        rebuilt, prompt_chars = asyncio.run(_rebuild(cold, "Topic 7"))
        stall = asyncio.run(_stall(cold, searches // 4))
        size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
        times.sort()
        return {"pages": pages, "build_s": round(built, 2), "build_per_page_ms": _ms(built / pages),
                "cold_load_ms": _ms(load), "search_p50_ms": _ms(statistics.median(times)),
                "search_p95_ms": _ms(times[int(len(times) * 0.95) - 1]), "write_new_ms": _ms(write_new),
                "rewrite_ms": _ms(rewrite), "check_ms": _ms(checked), "check_counts": report["counts"],
                "rebuild_wiki_ms": _ms(rebuilt), "rebuild_prompt_chars": prompt_chars,
                "max_loop_stall_ms": _ms(stall), "disk_mb": round(size / 1e6, 2)}


async def _rebuild(wiki: Wiki, slug: str) -> tuple[float, int]:
    """The wiki's share of one rebuild (an instant fake model) and the size of the prompt it builds."""
    seen = []

    async def instant(prompt: list[dict]) -> str:
        seen.append(sum(len(message["content"]) for message in prompt))
        return "Rebuilt from the source about [[Topic 1]].\n\n## Facts\n- founded: 1800"

    started = time.perf_counter()
    await rebuild.rebuild(wiki, slug, instant, "bench-model", "bench")
    return time.perf_counter() - started, seen[0]


async def _stall(wiki: Wiki, searches: int) -> float:
    """The longest gap between the ticks of a 5 ms ticker while writes, searches and a check run off the loop."""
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
    for number in range(searches):
        await asyncio.to_thread(wiki.write_page, f"Stall {number}", f"About [[Topic {number}]] river.", "concept",
                                ["source-0"])
        await asyncio.to_thread(wiki.search, "river energy", 8)
    await asyncio.to_thread(check.run, wiki)
    running = False
    await task
    return worst


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--pages", type=int, default=2000)
    parser.add_argument("--searches", type=int, default=200)
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args()
    result = measure(options.pages, options.searches)
    print(json.dumps(result, indent=None if options.json else 1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
