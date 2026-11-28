"""
The other defects of the owner's afternoon of 2026-11-25 (look before describing):
  - C2: analyze_image on a picture CarlEgid made answered as an OCR reader ("this image contains no text, numbers or
    formulas...", chat of 12:10 and 12:23): a picture made in the chat is now described as a scene
    (engine/tools/media/vision.py made_here, vision_service.SCENE_PROMPT); the person's own pictures keep the owner
    framing; the tool's schema is unchanged;
  - C4: every fix of a script added one more stamp to its name (five stamps by 15:55): one stamp, the new one
    (engine/tools/code/execution.py new_script_path, script_repair.script_stem);
  - files a script made that are not pictures: told only once read (engine/agents/loop/made_files.py).
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

from engine.agents.loop import made_files
from engine.tools.code import script_repair
from engine.tools.code.execution import new_script_path
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.media.vision import AnalyzeImageTool

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


# --------------------------------------------------------------------------- #
# C2: analyze_image describes a picture made in the chat as a scene
# --------------------------------------------------------------------------- #

def _context(services):
    async def emit(event):
        return None

    chat = services.conversations.create_conversation(model="m")
    return ToolContext(conversation_id=chat["id"], model_name="m", services=services, emit=emit)


def test_a_picture_made_in_the_chat_is_looked_at_as_a_scene(services, tmp_path):
    from engine.assistant.vision_service import OWNER_FRAMING, SCENE_PROMPT

    context = _context(services)
    services.vision.owner_framing = True
    asked = []

    async def chat(model, messages, think=None, **kwargs):
        asked.append(messages[0]["content"])
        return {"content": "Un triangolo grigio su sfondo bianco."}

    async def name():
        return "qwen3-vl:8b"
    services.vision._client = SimpleNamespace(chat=chat)
    services.vision._vision_model_name = name
    made = context.workspace / "outputs" / "montagna_innevata.png"
    made.write_bytes(PNG)
    theirs = tmp_path / "screenshot.png"
    theirs.write_bytes(PNG)
    tool = AnalyzeImageTool()
    answer = asyncio.run(tool.run({"path": str(made)}, context))
    assert answer.ok and asked[-1].startswith(SCENE_PROMPT) and "Transcribe exactly" not in asked[-1]
    asyncio.run(tool.run({"path": str(theirs)}, context))
    assert asked[-1].startswith(OWNER_FRAMING)                         # the person's own picture: read as before
    services.settings.agent.analyze_image_scene_mode = False
    asyncio.run(tool.run({"path": str(made)}, context))
    assert asked[-1].startswith(OWNER_FRAMING)
    assert set(tool.input_schema["properties"]) == {"path", "question"}  # the schema did not grow


# --------------------------------------------------------------------------- #
# C4: one stamp in a fixed script's name
# --------------------------------------------------------------------------- #

def test_a_fixed_script_keeps_one_stamp(tmp_path):
    chained = "20261125_155510_20261125_155425_20261125_155419_20261125_155326_montagna_innevata"
    path = new_script_path(tmp_path, chained)
    assert path.name.endswith("_montagna_innevata.py") and path.name.count("2026") == 1
    assert new_script_path(tmp_path, "20261125_155326_").name.endswith("_script.py")
    assert script_repair.script_stem(Path(f"{chained}.py")) == "montagna_innevata"
    assert script_repair.script_stem(Path("20261011_100100_clean_data_2.py")) == "clean_data"


# --------------------------------------------------------------------------- #
# Files a script made that are not pictures
# --------------------------------------------------------------------------- #

def _loop(coding=False, on=True):
    notes = []
    loop = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(made_files_note=on))),
                           _config=SimpleNamespace(stream_to_user=True, coding=coding), add_note=notes.append)
    return loop, notes


def test_files_a_script_made_are_told_only_once_read(tmp_path):
    loop, notes = _loop()
    files = [tmp_path / "data.csv", tmp_path / "melodia.wav", tmp_path / "plot.png"]
    made_files.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=files))
    assert len(notes) == 1 and "data.csv: not read in this turn" in notes[0] and "melodia.wav: a sound" in notes[0]
    assert "plot.png" not in notes[0]                                  # pictures: the visual check
    made_files.after_call(loop, {"name": "run_python"}, ToolResult("ok", files=files))
    assert len(notes) == 1                                             # each file named once a turn
    for loop_notes, call, result in [(_loop(coding=True), "run_python", ToolResult("ok", files=files)),
                                     (_loop(on=False), "run_python", ToolResult("ok", files=files)),
                                     (_loop(), "read_file", ToolResult("ok", files=files)),
                                     (_loop(), "run_python", ToolResult("ok", files=[tmp_path / "a.png"]))]:
        (other, other_notes) = loop_notes
        made_files.after_call(other, {"name": call}, result)
        assert other_notes == [], json.dumps(call)
