"""convert_tablature parses a JSON / ASCII tab off the event loop (review 2026-10-29)."""

from __future__ import annotations

import asyncio
import threading


def test_json_and_text_tabs_are_parsed_in_a_worker_thread(services, monkeypatch):
    from engine.formats.musician_files import tab
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.musician_files import ConvertTablatureTool

    threads = []
    real_from_json, real_ascii = tab.from_json, tab.read_ascii_tab

    def from_json(raw):
        threads.append(threading.current_thread())
        return real_from_json(raw)

    def read_ascii_tab(*args):
        threads.append(threading.current_thread())
        return real_ascii(*args)
    monkeypatch.setattr(tab, "from_json", from_json)
    monkeypatch.setattr(tab, "read_ascii_tab", read_ascii_tab)

    async def emit(event):
        return None

    context = ToolContext(conversation_id="tabs", model_name="m", services=services, emit=emit)
    tool = ConvertTablatureTool()
    made = asyncio.run(tool.run({"tab": {"tracks": [{"notes": [{"start": 0, "duration": 4, "string": 6, "fret": 3}]}]},
                                 "formats": ["tab"]}, context))
    assert made.ok, made.output
    far = asyncio.run(tool.run({"tab": {"tracks": [{"notes": [{"start": 1e8, "duration": 1, "string": 1, "fret": 0}]}]},
                                "formats": ["tab"]}, context))
    assert not far.ok and "too long" in far.output
    text = asyncio.run(tool.run({"text": "e|-0-1-|\nB|-----|\nG|-----|\nD|-----|\nA|-----|\nE|-----|\n",
                                 "formats": ["tab"]}, context))
    assert text.ok, text.output
    assert threads and all(thread is not threading.main_thread() for thread in threads)
