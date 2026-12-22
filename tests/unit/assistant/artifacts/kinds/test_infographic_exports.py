"""
The infographic's pdf is A4 (its page's @page rule, not the browser's US Letter) and its mp4 shows the whole page:
the entrance, then a steady scroll to the end and a still end (page_media.tour_plan). The real exports run only where
Chrome and ffmpeg are installed; the plan is checked everywhere.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.examples import BY_NAME, source
from engine.assistant.artifacts.kinds import page_media
from engine.assistant.artifacts.kinds.pdf import pdf_printer
from tests.support.kind_pages import whole


def _example():
    example = BY_NAME["coffee_infographic"]
    return source(example.name), example.title


def test_the_tour_plan_shows_the_whole_page():
    begin, scroll, length = page_media.tour_plan(1.75, 1600)
    assert begin == pytest.approx(1.75 + page_media.PAUSE_SECONDS)
    assert scroll == pytest.approx(1600 / page_media.SCROLL_PX_PER_SECOND)
    assert length == pytest.approx(begin + scroll + page_media.HOLD_SECONDS) and length > 8
    assert page_media.tour_plan(1.75, 0) == (1.75, 0.0, 1.75 + page_media.HOLD_SECONDS)   # a short page holds its end
    assert page_media.tour_plan(2.0, 50_000)[2] == page_media.MAX_TOUR_SECONDS            # a very long one goes faster
    assert page_media._scrolled(0.5, 2.0, 4.0, 900) == 0 and page_media._scrolled(9.0, 2.0, 4.0, 900) == 900
    assert 0 < page_media._scrolled(4.0, 2.0, 4.0, 900) < 900


def test_only_the_infographic_page_asks_for_a4():
    files, title = _example()
    page = whole(kinds.render("infographic", files, title))
    assert "@page { size: A4; margin: 12mm; }" in page
    for kind in ("document", "dashboard", "timeline"):
        other = kinds.render(kind, kinds.blank(kind, "x"), "x")["index.html"].decode()
        assert "size: A4" not in other, kind


@pytest.mark.skipif(pdf_printer() is None, reason="no PDF printer (Chrome / wkhtmltopdf) here")
def test_the_pdf_is_a4():
    files, title = _example()
    result = kinds.KINDS["infographic"].exports["pdf"].run(files, title)
    assert result.ok, result.message
    boxes = re.findall(rb"/MediaBox\s*\[\s*0\s+0\s+([\d.]+)\s+([\d.]+)\s*\]", result.content)
    assert boxes and all(abs(float(w) - 595.92) < 2 and abs(float(h) - 842.88) < 2 for w, h in boxes), boxes[:3]


@pytest.mark.skipif(page_media.missing_browser() is not None or not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                    reason="no Chrome or ffmpeg here")
def test_the_mp4_lasts_long_enough_to_show_the_whole_page(tmp_path):
    files, title = _example()
    result = kinds.KINDS["infographic"].exports["mp4"].run(files, title)
    assert result.ok, result.message
    video = tmp_path / "coffee.mp4"
    video.write_bytes(result.content)
    probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(video)],
                           capture_output=True, text=True, timeout=60, check=True)
    assert float(json.loads(probe.stdout)["format"]["duration"]) > 5
