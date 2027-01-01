"""
Credits of the downloaded assets a 3D video shows (engine/formats/scene3d/credits.py, render.deliver):
  - a CC BY asset is credited (title, author, page, licence with its URL, the catalogue, what was changed) in the MP4's
    own tags beside the AI-generated mark, in the poster's text chunks and, when asked, on an end card that makes the
    video longer by its seconds;
  - a CC0 asset needs none: no tag, no card, the video as without it (its provenance is only in the answer);
  - the encode command without credits is the one of before.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.formats.scene3d import credits, render

BY = {"id": "sketchfab_abc", "name": "Realistic Horse", "author": "Author B", "page": "https://sketchfab.com/3d-models/x",
      "licence": "CC BY 4.0", "licence_url": "https://creativecommons.org/licenses/by/4.0/", "source": "sketchfab",
      "attribution": True}
CC0 = {**BY, "id": "polyhaven_rock", "name": "Rock", "author": "Author P", "licence": "CC0 1.0 Universal",
       "source": "polyhaven", "attribution": False}
needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None,
                                  reason="ffmpeg is not installed")


def test_a_credit_names_title_author_source_licence_and_changes():
    text = credits.line(BY)
    assert text.startswith('"Realistic Horse" by Author B (https://sketchfab.com/3d-models/x), CC BY 4.0 '
                           "(https://creativecommons.org/licenses/by/4.0/), via Sketchfab")
    assert "changes: placed, scaled" in text and "via Poly Haven" in credits.line(CC0)


def test_tags_only_for_the_assets_that_ask_for_attribution():
    assert credits.metadata([CC0]) == {} and credits.metadata([]) == {}
    tags = credits.metadata([CC0, BY])
    assert "Realistic Horse" in tags["description"] and "Rock" not in tags["description"]
    assert tags["copyright"] == "Realistic Horse (c) Author B, CC BY 4.0"


def test_the_encode_command_with_and_without_credits():
    plain = render.encode_command(Path("/j/frames"), 24, "standard", Path("/o/v.mp4"))
    assert "-metadata" not in plain and "-filter_complex" not in plain
    tagged = render.encode_command(Path("/j/frames"), 24, "standard", Path("/o/v.mp4"),
                                   tags={"description": "credits"}, card=(Path("/j/card.png"), 4, 640, 361))
    text = " ".join(tagged)
    assert "-metadata description=credits" in text and "-loop 1 -framerate 24 -t 4 -i /j/card.png" in text
    assert "concat=n=2:v=1:a=0[v]" in text and "scale=640:360" in text and tagged[-1] == "/o/v.mp4"


def test_the_card_is_a_picture_of_the_video_size(tmp_path):
    from PIL import Image

    path = credits.card(tmp_path / "card.png", (641, 361), [BY, CC0])
    with Image.open(path) as image:
        assert image.size == (640, 360) and image.getextrema() != ((18, 18), (18, 18), (22, 22))   # text drawn


def _job(tmp_path: Path) -> Path:
    from PIL import Image

    job = tmp_path / "job"
    (job / "frames").mkdir(parents=True)
    for frame in range(1, 25):
        Image.new("RGB", (64, 36), (40 + frame, 90, 140)).save(job / "frames" / f"frame_{frame:04d}.png")
    return job


def _probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration:format_tags", "-of", "json",
                          str(path)], capture_output=True, text=True, check=True).stdout
    return json.loads(out)["format"]


@needs_ffmpeg
def test_a_cc_by_asset_is_credited_in_the_video_and_its_poster(tmp_path):
    from PIL import Image

    from engine.storage import ai_mark

    context = SimpleNamespace(workspace=tmp_path / "chat", services=None, conversation_id="c")
    plan = {"fps": 24, "quality": "preview", "frame_start": 1, "frame_end": 24, "resolution": [64, 36],
            "outputs": {"poster": True}}
    done = asyncio.run(render.deliver(context, _job(tmp_path), plan, "horse", credits=[BY, CC0], card_seconds=2))
    assert done.error == ""
    found = _probe(done.video)
    assert "Realistic Horse" in found["tags"]["description"] and "Author B" in found["tags"]["copyright"]
    assert found["tags"]["DigitalSourceType"].endswith("trainedAlgorithmicMedia")      # the AI mark beside them
    assert float(found["duration"]) == pytest.approx(3.0, abs=0.15)                      # 1 s of frames + the card
    with Image.open(done.poster) as poster:
        assert "Realistic Horse" in poster.info["Description"]
    assert ai_mark.TEXT.encode() in done.poster.read_bytes()


@needs_ffmpeg
def test_a_cc0_asset_changes_nothing_in_the_video(tmp_path):
    context = SimpleNamespace(workspace=tmp_path / "chat", services=None, conversation_id="c")
    plan = {"fps": 24, "quality": "preview", "frame_start": 1, "frame_end": 24, "resolution": [64, 36],
            "outputs": {"poster": True}}
    done = asyncio.run(render.deliver(context, _job(tmp_path), plan, "rock", credits=[CC0], card_seconds=2))
    found = _probe(done.video)
    assert "description" not in found["tags"] and "copyright" not in found["tags"]
    assert float(found["duration"]) == pytest.approx(1.0, abs=0.1)
