"""
The HTML and JSONL chat exports (engine/formats/chat_export, UNS-16): one self-contained page that loads nothing
(Content-Security-Policy, no script, no link, no web font, files as data: URIs within the caps and listed beyond
them, a web image a link), the speaker labels, code highlighted, the page's words in the export's language, the
earlier versions folded; JSONL one message a line in the importer's turn layout, the hidden lines marked; 1000
messages exported in well under a second.
"""

from __future__ import annotations

import base64
import json
import re
import sys
import time
from pathlib import Path

from engine.formats.chat_export import Embedder, Words, chat_lines, chat_page
from engine.storage.conversation_timeline import build

PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
CHAT = {"id": "c" * 32, "title": "A <chat>", "interlocutor": {"id": "person:p", "label": "Ada.Byron"},
        "user_label": "owner"}
IMAGE, BIG, GONE = "a" * 32, "b" * 32, "d" * 32


def _message(ident: str, role: str, content: str = "", **extra) -> dict:
    return {"id": ident, "seq": 0, "conversation_id": CHAT["id"], "role": role, "content": content,
            "created_at": "2026-11-24T10:05:00+00:00", "attachments": [], "tool_calls": [], **extra}


def _files(tmp_path: Path):
    image = tmp_path / "dot.png"
    image.write_bytes(PNG)
    big = tmp_path / "big.bin"
    big.write_bytes(b"x" * 4096)
    return {IMAGE: image, BIG: big}.get


def _chat() -> tuple[list[dict], list[dict]]:
    messages = [
        _message("u1", "user", "Show me <b>code</b>"),
        _message("a1", "assistant", "Here:\n\n```python\ndef area(r):\n    return 3.14 * r * r\n```\n\n"
                 f"![dot](/api/files/{IMAGE}) and ![map](https://maps.example.org/embed?x=1)",
                 thinking="I think about it", tool_calls=[{"id": "k1", "name": "web_search", "arguments": {"q": "x"}}],
                 attachments=[{"id": IMAGE, "kind": "image", "name": "dot.png", "mime": "image/png",
                               "path": "/secret/dot.png"},
                              {"id": BIG, "kind": "file", "name": "big.bin", "mime": "application/octet-stream"},
                              {"id": GONE, "kind": "image", "name": "gone.png", "mime": "image/png"},
                              {"kind": "suggestions", "name": "suggestions", "options": ["a"]},
                              {"kind": "sources", "items": [{"n": 1, "url": "https://example.org/a", "title": "A"}]}]),
        _message("t1", "tool", "result text", tool_call_id="k1", tool_name="web_search", tool_ok=True),
    ]
    hidden = [_message("h1", "assistant", "an older answer", variant_group="u1", variant_index=1)]
    return messages, hidden


def _page(tmp_path, hidden=(), language="", file_cap=1024, printable=False) -> tuple[str, Embedder]:
    messages, _ = _chat()
    words = Words(language)
    embedder = Embedder(_files(tmp_path), words, file_cap=file_cap)
    return chat_page(CHAT, build(CHAT, messages, list(hidden)), embedder, words, printable=printable), embedder


def test_the_page_is_self_contained_and_loads_nothing(tmp_path):
    page, embedder = _page(tmp_path)
    assert 'http-equiv="Content-Security-Policy"' in page and "default-src 'none'" in page
    assert "<script" not in page and "<link" not in page and "@import" not in page and "url(" not in page
    assert not re.search(r'<(img|video|audio)[^>]+src="(?!data:)', page)          # every source a data: URI
    assert 'src="data:image/png;base64,' in page                                    # the attachment and the inline one
    assert '<a href="https://maps.example.org/embed?x=1" rel="noopener noreferrer">map</a>' in page   # a web image
    assert "big.bin (4 KB): not embedded, over the 1 KB limit of an export" in page
    assert "gone.png: not embedded, the file is not available" in page
    assert embedder.listed == ["big.bin", "gone.png"]
    assert "/secret/dot.png" not in page and "suggestions" not in page


def test_labels_code_and_text_are_kept_and_escaped(tmp_path):
    page, _ = _page(tmp_path)
    assert '<span class="label">owner:</span>' in page and '<span class="label">Ada.Byron:</span>' in page
    assert '<span class="tk-k">def</span>' in page                                  # highlighted, offline
    assert "Show me &lt;b&gt;code&lt;/b&gt;" in page and "<title>A &lt;chat&gt;</title>" in page
    assert '<details class="thinking">' in page and "I think about it" in page
    assert "Uses the tool web_search" in page and '<details class="tool">' in page and "result text" in page
    assert '<a href="https://example.org/a"' in page                                # the answer's sources


def test_earlier_versions_only_when_given_and_open_when_printed(tmp_path):
    _, hidden = _chat()
    assert "an older answer" not in _page(tmp_path)[0]
    page, _ = _page(tmp_path, hidden)
    assert '<details class="version"><summary>Earlier version 1 of the answer · Not shown in the chat' in page
    assert page.index("result text") < page.index("an older answer")
    assert '<details class="version" open>' in _page(tmp_path, hidden, printable=True)[0]


def test_the_page_speaks_the_interface_language(tmp_path):
    page, _ = _page(tmp_path, language="it")
    assert '<html lang="it">' in page and "Esportata da CarlEgid il" in page and "Usa lo strumento web_search" in page
    assert "Ragionamento" in page


def test_jsonl_is_one_message_a_line_in_the_importer_layout(tmp_path):
    messages, hidden = _chat()
    lines = [json.loads(line) for line in chat_lines(build(CHAT, messages, hidden)).splitlines()]
    assert [line["role"] for line in lines] == ["user", "assistant", "tool", "assistant"]
    user, answer, tool, older = lines
    assert user == {"role": "user", "content": "Show me <b>code</b>",
                    "meta": {"conversation_id": CHAT["id"], "message_id": "u1", "seq": 0, "speaker": "owner",
                             "time": "2026-11-24T10:05:00+00:00", "attachments": []}}
    assert answer["tool_calls"] == [{"id": "k1", "type": "function", "function": {"name": "web_search",
                                                                                  "arguments": {"q": "x"}}}]
    assert answer["meta"]["speaker"] == "Ada.Byron" and answer["meta"]["thinking"] == "I think about it"
    assert all("path" not in card for card in answer["meta"]["attachments"])
    assert tool["tool_call_id"] == "k1" and tool["name"] == "web_search" and tool["meta"]["tool_ok"] is True
    assert older["meta"]["hidden"] is True and older["meta"]["version"] == {"kind": "answer", "number": 1,
                                                                            "group": "u1"}
    assert "hidden" not in answer["meta"]


def test_a_thousand_messages_export_in_well_under_a_second(tmp_path):
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts" / "bench"))
    import chat_export_bench

    # CPU time, best of 2 (the first run pays the one-off imports and caches): a busy machine stretches the wall clock
    # (1.1 s measured at load 70 for the html page), not the work itself
    report = chat_export_bench.run(1000, 2, clock=time.process_time)["formats"]
    assert report["html"]["seconds"] < 1.0 and report["jsonl"]["seconds"] < 1.0, report    # measured: 70 / 4 ms
