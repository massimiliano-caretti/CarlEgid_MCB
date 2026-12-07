"""
A/B of the LLM Wiki with a real chat model (TODO_LIST LW1, docs/LLM_WIKI.md section 6): does a page written by the
model keep its source's facts, does a page rewritten from its own earlier text (summary drift) lose them or invent
others, and does a rebuild from the sources (engine/assistant/llm_wiki/rebuild.py) win them back?

For each of N real documents of this repository (docs/*.md, the first ones with enough numbers, in name order; the
first --chars characters of each), in a temporary wiki:

  written   the model writes the page from the source (the rebuild's own prompt: sources only)
  drifted   the page rewritten --rewrites times from its previous text only (no source), as repeated edits do
  rebuilt   rebuild.rebuild(): the page rewritten from its cited source only, never from its earlier text

Measured without a model (deterministic, on the texts): retention = the source's numbers (2+ characters, "1,000" =
"1000") that the page still states; invented = the page's numbers that the source does not state; the wiki check's
findings at the end; the calls' seconds. The model is called the way CarlEgid calls Ollama (/api/chat, thinking off,
a short keep_alive so the GPU is given back). It yields to the owner: before each call it waits while a chat runs on
the live CarlEgid (scripts/training/lora_backend_bench.py chats_active), and stops at --max-minutes.

    python scripts/bench/llm_wiki_ab.py [--model qwen3.5:4b] [--docs 10] [--rewrites 2] [--chars 3000]
                                        [--max-minutes 30] [--out FILE]
Run it under the GPU lock the other GPU jobs use (flock), with the GPU free.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import statistics
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
for extra in (ROOT, ROOT / "scripts" / "training"):
    if str(extra) not in sys.path:
        sys.path.insert(0, str(extra))

from engine.assistant.llm_wiki import check, rebuild  # noqa: E402
from engine.assistant.llm_wiki.store import Wiki  # noqa: E402

OLLAMA = "http://127.0.0.1:11434"
NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])")
MIN_NUMBERS = 8
DRIFT_PROMPT = ("You maintain a page of a knowledge base. Rewrite the page below to make it clearer and better "
                "organised for a reader. Answer with the page's markdown body only: no title line, no preamble.")


def numbers(text: str) -> set[str]:
    found = set()
    for raw in NUMBER.findall(text or ""):
        value = raw.replace(",", "").rstrip(".")
        if len(value) >= 2:
            found.add(value)
    return found


def score(page: str, source: str) -> dict:
    wanted, stated = numbers(source), numbers(page)
    return {"retention": round(len(wanted & stated) / max(1, len(wanted)), 3),
            "invented": round(len(stated - wanted) / max(1, len(stated)), 3),
            "chars": len(page)}


def documents(count: int, chars: int) -> list[tuple[str, str]]:
    chosen = []
    for path in sorted((ROOT / "docs").glob("*.md")):
        text = path.read_text(encoding="utf-8")[:chars]
        if len(numbers(text)) >= MIN_NUMBERS:
            chosen.append((path.stem, text))
        if len(chosen) >= count:
            break
    return chosen


def live_chats() -> list:
    try:
        from lora_backend_bench import chats_active
    except Exception:                                    # noqa: BLE001 - the bench still runs without the check
        return []
    return chats_active()


class Model:
    def __init__(self, name: str, deadline: float):
        self.name = name
        self.deadline = deadline
        self.seconds: list[float] = []
        self.client = httpx.AsyncClient(timeout=600)

    async def __call__(self, messages: list[dict]) -> str:
        while live_chats():                              # the owner chats: wait, the bench is not urgent
            if time.monotonic() > self.deadline:
                raise TimeoutError("a live chat kept the GPU until the time limit")
            print("waiting: a chat is running on the live CarlEgid", flush=True)
            await asyncio.sleep(15)
        if time.monotonic() > self.deadline:
            raise TimeoutError("time limit reached")
        started = time.perf_counter()
        response = await self.client.post(f"{OLLAMA}/api/chat", json={
            "model": self.name, "messages": messages, "stream": False, "think": False, "keep_alive": "2m",
            "options": {"temperature": 0.2, "num_ctx": 8192}})
        response.raise_for_status()
        self.seconds.append(time.perf_counter() - started)
        return str((response.json().get("message") or {}).get("content") or "")


async def run(options) -> dict:
    deadline = time.monotonic() + options.max_minutes * 60
    model = Model(options.model, deadline)
    rows, stopped = [], ""
    with tempfile.TemporaryDirectory() as folder:
        wiki = Wiki(Path(folder) / "wiki")
        try:
            for stem, text in documents(options.docs, options.chars):
                source = wiki.add_source(stem, text, by="ab")["id"]
                title = f"About {stem}"
                wiki.write_page(title, "(placeholder)", "summary", [source], model=options.model, by="ab")
                first = await rebuild.rebuild(wiki, title, model, options.model, "ab")          # written from the source
                row = {"doc": stem, "source_numbers": len(numbers(text)),
                       "written": score(wiki.pages[first["slug"]].body, text)}
                for _ in range(options.rewrites):                                             # drift: no source
                    page = wiki.pages[first["slug"]]
                    body = rebuild.clean(await model([{"role": "system", "content": DRIFT_PROMPT},
                                                      {"role": "user", "content": page.body}]))
                    if body:
                        wiki.write_page(title, body, "summary", [source], model=options.model, by="ab-drift")
                row["drifted"] = score(wiki.pages[first["slug"]].body, text)
                await rebuild.rebuild(wiki, title, model, options.model, "ab")                  # from the source
                row["rebuilt"] = score(wiki.pages[first["slug"]].body, text)
                rows.append(row)
                print(json.dumps(row), flush=True)
        except TimeoutError as exc:
            stopped = str(exc)
        findings = check.run(wiki, rewrite_limit=options.rewrites)["counts"] if rows else {}
    await model.client.aclose()

    def mean(arm: str, key: str) -> float | None:
        values = [row[arm][key] for row in rows if arm in row]
        return round(statistics.mean(values), 3) if values else None

    summary = {arm: {key: mean(arm, key) for key in ("retention", "invented", "chars")}
               for arm in ("written", "drifted", "rebuilt")}
    return {"model": options.model, "docs": len(rows), "rewrites": options.rewrites, "chars": options.chars,
            "calls": len(model.seconds), "call_s_median": round(statistics.median(model.seconds), 2)
            if model.seconds else None, "total_call_s": round(sum(model.seconds), 1), "summary": summary,
            "check_counts_at_end": findings, "stopped": stopped, "rows": rows}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("--model", default="qwen3.5:4b")
    parser.add_argument("--docs", type=int, default=10)
    parser.add_argument("--rewrites", type=int, default=2)
    parser.add_argument("--chars", type=int, default=3000)
    parser.add_argument("--max-minutes", type=float, default=30)
    parser.add_argument("--out", type=Path)
    options = parser.parse_args()
    result = asyncio.run(run(options))
    text = json.dumps(result, indent=1)
    print(text)
    if options.out:
        options.out.write_text(text + "\n", encoding="utf-8")
    return 0 if result["docs"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
