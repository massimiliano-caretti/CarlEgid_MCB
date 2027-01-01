"""
Cost of the chat exports (UNS-16: engine/api/chat_export.py, engine/formats/chat_export/) on a synthetic chat: no
model, no network, no database. Builds N messages (user questions, answers in Markdown with a fenced code block every
third one, tool calls and results, speaker labels, a few kept earlier versions) and times each writer, best of
--repeat runs: Markdown and JSON (the exports before UNS-16, the baseline), HTML and JSONL. The page's images are
embedded from a temporary file (one small PNG shown by every tenth answer).

    python scripts/bench/chat_export_bench.py [--messages 1000] [--repeat 5] [--json]
"""

from __future__ import annotations

import argparse
import base64
import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.formats.chat_export import Embedder, Words, chat_lines, chat_page  # noqa: E402
from engine.storage.conversation_export import conversation_to_markdown  # noqa: E402
from engine.storage.conversation_timeline import build  # noqa: E402

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
CODE = "```python\ndef area(radius: float) -> float:\n    # the circle's area\n    return 3.14159 * radius ** 2\n```"
FILE_ID = "f" * 32


def synthetic_chat(count: int) -> tuple[dict, list[dict], list[dict]]:
    conversation = {"id": "c" * 32, "title": "Benchmark chat", "interlocutor": {"id": "person:p", "label": "Ada.Byron"},
                    "user_label": "Owner.Name"}
    messages, hidden = [], []
    for index in range(count):
        stamp = f"2026-11-{1 + index // 400:02d}T{(index // 20) % 24:02d}:{index % 60:02d}:00+00:00"
        base = {"id": f"{index:032x}", "seq": index, "conversation_id": conversation["id"], "created_at": stamp,
                "attachments": [], "tool_calls": [], "thinking": None, "model": "model:9b"}
        if index % 2 == 0:
            messages.append({**base, "role": "user", "content": f"Question {index}: how does **this** work?"})
            continue
        text = f"## Answer {index}\n\nA paragraph with *emphasis*, `code` and a [link](https://example.org).\n\n" \
               "- one\n- two\n"
        if index % 3 == 0:
            text += "\n" + CODE
        if index % 10 == 1:
            text += f"\n\n![picture](/api/files/{FILE_ID})"
            base["attachments"] = [{"id": FILE_ID, "kind": "image", "name": "dot.png", "mime": "image/png"}]
        if index % 7 == 0:
            base["tool_calls"] = [{"id": f"call{index}", "name": "web_search", "arguments": {"query": "x" * 40}}]
        messages.append({**base, "role": "assistant", "content": text})
        if index % 50 == 1:
            hidden.append({**base, "id": f"h{index:031x}", "role": "assistant", "content": "An earlier answer.",
                           "variant_group": f"{index - 1:032x}", "variant_index": 1})
    return conversation, messages, hidden


def _best(function, repeat: int, clock=time.perf_counter) -> tuple[float, int]:
    best, size = float("inf"), 0
    for _ in range(repeat):
        started = clock()
        out = function()
        best = min(best, clock() - started)
        size = len(out)
    return best, size


def run(count: int, repeat: int, clock=time.perf_counter) -> dict:
    """Best time of each writer; `clock` time.process_time measures CPU (what a test on a loaded machine checks)."""
    conversation, messages, hidden = synthetic_chat(count)
    with tempfile.TemporaryDirectory(prefix="carlegid-export-bench-") as folder:
        image = Path(folder) / "dot.png"
        image.write_bytes(PNG)
        resolve = {FILE_ID: image}.get

        def html() -> str:
            words = Words("it")
            return chat_page(conversation, build(conversation, messages, hidden), Embedder(resolve, words), words)

        results = {
            "md": _best(lambda: conversation_to_markdown(conversation, messages), repeat, clock),
            "json": _best(lambda: json.dumps({**conversation, "messages": messages}, ensure_ascii=False, indent=2),
                          repeat, clock),
            "html": _best(html, repeat, clock),
            "jsonl": _best(lambda: chat_lines(build(conversation, messages, hidden)), repeat, clock),
        }
    return {"messages": count, "repeat": repeat,
            "formats": {name: {"seconds": round(seconds, 4), "bytes": size} for name, (seconds, size) in results.items()}}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--messages", type=int, default=1000)
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    report = run(args.messages, args.repeat)
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"{report['messages']} messages, best of {report['repeat']}:")
    for name, row in report["formats"].items():
        print(f"  {name:6} {row['seconds'] * 1000:8.1f} ms  {row['bytes'] / 1024:8.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
