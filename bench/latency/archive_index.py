"""
The chat archive's search index (TODO_LIST PERF-8): engine/agents/virtual_context/index.py's tokenizer and BM25 build
on 1,000 realistic chunks, median of repeats, the tokenizer chosen by engine/core/ports.py ("tokenize").

  CORPORA  code    ~1.5 KB excerpts of the repository's own engine/*.py files (whole lines, sorted files, a fixed
                   stride: the same chunks on the same checkout; the commit is in the output)
           prose   Italian and English sentences with accents, apostrophes, numbers, dates, paths, and letters of other
                   scripts in almost every chunk (CJK, Greek, Arabic digits, ligatures...): the hardest case
           chat    the same sentences with only Western letters, plus curly quotes, dashes, euro signs and emoji
           mixed   code and prose in turn, as a coding chat's archive (code, tool output, answers)
  TIMED    tokenize  every chunk tokenized once (the archive's "label path\\ntext" form)
           build     a new Bm25Index with every chunk added (tokenize included: what a first search pays)
           search    the whole first search of a chat without the database: IndexCache.get over the chunks (the build),
                     the query tokenized, Bm25Index.search; then the same search again on the warm index
  MEMO     tokenize_fast keeps each distinct word's expansion (MEMO_WORDS): --warm-memo keeps it between repeats
           (an engine that already indexed other chats); by default it is emptied before each repeat (the first
           search after a start, the worst case)

    python bench/latency/archive_index.py [--repeat 7] [--chunks 1000] [--corpus code prose chat mixed] [--warm-memo]
        [--json out.json]
CARLEGID_REFERENCE_PORTS=1 measures the pure reference tokenizer instead.
"""

from __future__ import annotations

import argparse
import json
import random
import statistics
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHUNK_CHARS = 1500
SEED = 8
QUERY = "parseConfig timeout_ms engine/core/ports.py perché il giardino domani 東京 error"

IT = ("perché", "città", "però", "già", "più", "così", "l'archivio", "dell'utente", "giardino", "domani", "sera",
      "progetto", "risposta", "modello", "memoria", "finestra", "lettera", "fiume", "musica", "luce", "qualità",
      "il", "la", "di", "che", "e", "un", "una", "per", "con", "del", "della", "è", "sarà", "verità", "ventitré")
EN = ("the", "garden", "project", "tomorrow", "evening", "answer", "model", "memory", "window", "because", "result",
      "careful", "simple", "question", "river", "light", "it's", "don't", "naïve", "café", "résumé", "coöperate")
ODD = ("東京", "日本語のテキスト", "数据库连接", "한국어", "😀", "🚀🔥", "👩‍💻", "Ünïcödé", "ﬁle", "ǅemal", "İstanbul",
       "straße", "Ωmega", "x²", "½", "٣٤٥", "₂", "Ⅻ", "e\u0301", "a\u200bb", "\u00a0", "ℌ", "𝔘𝔫𝔦", "Ａｂｃ")
CHAT = ("\u2019", "\u201cs\u00ec\u201d", "\u2014", "\u2026", "10\u20ac", "\U0001f600", "\U0001f680\U0001f525",
        "\U0001f469\u200d\U0001f4bb", "20\u00b0C", "\u00abcos\u00ec\u00bb", "\u00bd", "x\u00b2")
MARKS = (".", ",", ";", ":", "!", "?", "...", " -", " (", ")", "'", '"', " /")
PATHS = ("engine/agents/virtual_context/index.py", "~/notes/2026-12-21.md", "config/settings.yaml",
         "data/città/elenco.csv", "v1.2.3", "3.14", "README.md", "https://example.org/a/b?c=1", "parseConfig",
         "timeout_ms", "HTTPServerError", "XMLHttpRequest", "__init__", "_private", "snake_case_name", "file.tar.gz")


def code_chunks(count: int) -> list[str]:
    """~1.5 KB excerpts (whole lines) of the engine's Python files, a fixed stride over the sorted files."""
    files = sorted((ROOT / "engine").rglob("*.py"))
    stride = max(1, len(files) // count)
    picked = files[::stride]
    seen = set(picked)
    chunks: list[str] = []
    for path in picked + [path for path in files if path not in seen]:   # an empty file is skipped, never short
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
        start = len(lines) // 3
        excerpt, size = [], 0
        for line in lines[start:]:
            if size + len(line) > CHUNK_CHARS and excerpt:
                break
            excerpt.append(line)
            size += len(line)
        if excerpt:
            chunks.append(f"read_file {path.relative_to(ROOT).as_posix()}\n" + "".join(excerpt))
        if len(chunks) == count:
            break
    return chunks


def prose_chunk(rng: random.Random, odd: tuple[str, ...] = ODD) -> str:
    words: list[str] = []
    while sum(len(word) + 1 for word in words) < CHUNK_CHARS:
        pick = rng.random()
        pool = odd if pick < 0.06 else PATHS if pick < 0.12 else IT if pick < 0.56 else EN
        word = rng.choice(pool)
        if rng.random() < 0.08:
            word = word.capitalize() if rng.random() < 0.5 else word.upper()
        if rng.random() < 0.05:
            word += str(rng.randint(0, 2026))
        words.append(word + (rng.choice(MARKS) if rng.random() < 0.15 else ""))
    return " ".join(words)[:CHUNK_CHARS]


def corpus(kind: str, count: int) -> list[str]:
    rng = random.Random(SEED)
    if kind == "prose":
        return [prose_chunk(rng) for _ in range(count)]
    if kind == "chat":
        return [prose_chunk(rng, CHAT) for _ in range(count)]
    if kind == "code":
        return code_chunks(count)
    code = code_chunks(count)
    return [code[i % len(code)] if i % 2 == 0 else prose_chunk(rng) for i in range(count)]


class ListArchive:
    """The two calls IndexCache makes to the archive, answered from a list (no database)."""

    def __init__(self, texts: list[str]):
        self.rows = [{"id": i + 1, "label": "tool", "path": None, "text": text, "number": i + 1}
                     for i, text in enumerate(texts)]

    def chunks(self, conversation_id: str, after_id: int = 0) -> list[dict]:
        return [dict(row) for row in self.rows if row["id"] > after_id]

    def chunk_count(self, conversation_id: str, up_to_id: int) -> int:
        return sum(1 for row in self.rows if row["id"] <= up_to_id)


def _ms(function) -> float:
    started = time.perf_counter()
    function()
    return (time.perf_counter() - started) * 1000


def measure(texts: list[str], repeat: int, warm_memo: bool) -> dict:
    from engine.agents.virtual_context import index as module

    forms = [f"tool \n{text}" for text in texts]          # IndexCache.add's "label path\ntext" (no path)
    archive = ListArchive(texts)
    query = QUERY
    samples: dict[str, list[float]] = {"tokenize": [], "build": [], "first_search": [], "warm_search": []}
    for _ in range(repeat + 1):                          # the first round warms imports and regexes: not counted
        rounds = {}

        def clear() -> None:
            if not warm_memo:
                module._expansions.clear()

        clear()
        rounds["tokenize"] = _ms(lambda: [module.tokenize(text) for text in forms])
        clear()

        def build():
            index = module.Bm25Index()
            for number, text in enumerate(forms, 1):
                index.add(number, text)
        rounds["build"] = _ms(build)
        clear()
        cache = module.IndexCache()

        def search():
            index, _ = cache.get("bench", archive)
            return index.search(module.tokenize(query), top_k=40)
        rounds["first_search"] = _ms(search)
        rounds["warm_search"] = _ms(search)
        if _ > 0:
            for key, value in rounds.items():
                samples[key].append(value)
    return {key: {"median_ms": round(statistics.median(values), 2), "min_ms": round(min(values), 2)}
            for key, values in samples.items()}


def _commit() -> str:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True,
                              timeout=10).stdout.strip()
    except Exception:
        return ""


def main(argv: list[str] | None = None) -> dict:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--repeat", type=int, default=7)
    parser.add_argument("--chunks", type=int, default=1000)
    parser.add_argument("--corpus", nargs="+", choices=("code", "prose", "chat", "mixed"),
                        default=["code", "prose", "chat", "mixed"])
    parser.add_argument("--warm-memo", action="store_true")
    parser.add_argument("--json", type=Path)
    arguments = parser.parse_args(argv)

    from engine.core import ports

    report = {"commit": _commit(), "python": sys.version.split()[0], "repeat": arguments.repeat,
              "chunks": arguments.chunks, "warm_memo": arguments.warm_memo, "corpora": {}}
    for kind in arguments.corpus:
        texts = corpus(kind, arguments.chunks)
        report["corpora"][kind] = {"chunks": len(texts), "chars": sum(map(len, texts)),
                                   **measure(texts, arguments.repeat, arguments.warm_memo)}
    report["tokenizer"] = ports.in_use()["tokenize"]
    text = json.dumps(report, indent=1, ensure_ascii=False)
    if arguments.json:
        arguments.json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return report


if __name__ == "__main__":
    main()
