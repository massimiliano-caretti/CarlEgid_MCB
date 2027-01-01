"""
A pack's `unless` (engine/agents/prompts/instruction_packs.py): the requests that use its words for another job. The
video pack answered to "a 3D video" (made by the 3D tool) and to "a video game" (which contains "video").
"""

from __future__ import annotations

from pathlib import Path

import pytest

from engine.agents.prompts.instruction_packs import InstructionPackLibrary, parse_pack

BUILTIN = Path(__file__).resolve().parents[4] / "config" / "instruction_packs"


@pytest.mark.parametrize("request_text, found", [
    ("metti la musica a questo video", True), ("cut this video to thirty seconds", True),
    ("fai un filmato di dieci secondi del mare", True),
    ("fammi un video 3D di un delfino", False), ("un filmato tridimensionale di una casa", False),
    ("a video of a ball rendered with Blender", False), ("crea un videogioco con tre livelli", False),
    ("make a video game with cars", False), ("haz un videojuego de coches", False)])
def test_the_video_pack(tmp_path, request_text, found):
    library = InstructionPackLibrary(BUILTIN, tmp_path / "none")
    assert ("video" in [pack.name for pack in library.match(request_text)]) is found
    assert library.get("video") is not None                       # load_instructions still opens it


def test_a_pack_without_it_is_as_before(tmp_path):
    file = tmp_path / "boats.md"
    file.write_text("---\nname: boats\ndescription: About boats\ntriggers: \\bboats?\\b\n---\nRow.\n", encoding="utf-8")
    pack = parse_pack(file, "user")
    assert pack.unless is None and pack.matches("a boat and two boats") == 2
