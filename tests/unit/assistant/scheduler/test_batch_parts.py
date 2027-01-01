"""
A long file of a nightly batch job processed in parts (batch_parts.py, 2026-11-14): with max_parts_per_file > 1 every
part is processed and the results become one answer (a translation in order, a summary through a combining call);
with the default 1 the file is cut as before. Against a fake model.
"""

from __future__ import annotations

import asyncio
import dataclasses

from engine.assistant.scheduler import batch_parts
from tests.unit.integrations.test_sharing_bridge_batch import _batch


def test_split_keeps_paragraphs_and_says_what_is_left():
    text = "\n\n".join(f"Paragraph {i} " + "word " * 40 for i in range(10))
    parts, left = batch_parts.split(text, 600, 20)
    assert len(parts) > 1 and not left and all(len(part) <= 600 for part in parts)
    assert all(part.startswith("Paragraph") for part in parts)               # cut at paragraph boundaries
    few, left = batch_parts.split(text, 600, 2)
    assert len(few) == 2 and left
    assert batch_parts.split("short", 600, 3) == (["short"], False)


class PartsChat:
    def __init__(self):
        self.prompts: list[str] = []

    async def __call__(self, model, messages, tools=None, think=None, options=None):
        prompt = messages[-1]["content"]
        self.prompts.append(prompt)
        if "Make them ONE answer" in prompt:
            return {"content": "Combined summary"}
        part = prompt.split("(part ", 1)[1].split(" ", 1)[0] if "(part " in prompt else "whole"
        return {"content": f"result {part}"}


def _run(services, monkeypatch, tmp_path, preset, parts):
    chat = PartsChat()
    monkeypatch.setattr(services.ollama, "chat", chat)
    services.settings = dataclasses.replace(services.settings, batch_jobs=dataclasses.replace(
        services.settings.batch_jobs, max_chars_per_file=1000, max_parts_per_file=parts))
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "long.txt").write_text("\n\n".join("A paragraph of the long file. " * 6 for _ in range(12)))
    runner = _batch(services, monkeypatch)
    job = runner.create_job(None, folder=str(folder), pattern="*.txt", preset=preset, language="English")
    asyncio.run(runner.tick(wait=True))
    return chat, runner.store.files(job["id"])[0]


def test_a_summary_of_a_long_file_is_made_of_all_its_parts(services, monkeypatch, tmp_path):
    chat, item = _run(services, monkeypatch, tmp_path, "summarize", 8)
    part_calls = [p for p in chat.prompts if "(part " in p]
    assert len(part_calls) >= 3 and "Make them ONE answer" in chat.prompts[-1]
    assert item["status"] == "done" and item["result"] == "Combined summary"


def test_a_translation_is_joined_in_order_without_a_combining_call(services, monkeypatch, tmp_path):
    chat, item = _run(services, monkeypatch, tmp_path, "translate", 8)
    assert not any("Make them ONE answer" in p for p in chat.prompts)
    assert item["result"].startswith("result 1\n\nresult 2")


def test_the_default_cuts_the_file_as_before(services, monkeypatch, tmp_path):
    chat, item = _run(services, monkeypatch, tmp_path, "summarize", 1)
    assert len(chat.prompts) == 1 and "(part " not in chat.prompts[0]
    assert "only the first part of the file was processed" in item["result"]
