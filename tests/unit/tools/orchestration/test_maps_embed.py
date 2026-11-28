"""
show_to_user with a Google Maps link (found live 2026-10-23: the side panel showed Google's cookie consent page, the
headless screenshot of a page that refuses to be framed): the link becomes Google's own embeddable map page
(?q=...&output=embed), shown live in the panel, with no screenshot and no browser run.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from engine.tools.orchestration import presentation
from engine.tools.orchestration.presentation import ShowToUserTool, maps_embed_url

EMBED = "https://www.google.com/maps?q={}&output=embed"


@pytest.mark.parametrize("url, query", [
    ("https://www.google.com/maps/dir/11+Barton+Rd,+Oxford+CB3+9JZ", "11+Barton+Rd%2C+Oxford+CB3+9JZ"),
    ("https://www.google.com/maps/place/The+Red+Bull/@52.2,0.11,17z/data=!3m1", "The+Red+Bull"),
    ("https://www.google.com/maps/search/pub+Jericho", "pub+Jericho"),
    ("https://maps.google.com/?q=Oxford", "Oxford"),
    ("https://www.google.com/maps/@52.2053,0.1218,15z", "52.2053%2C0.1218"),
    ("https://www.google.com/maps/dir/?api=1&destination=Jericho", "Jericho"),
])
def test_maps_links_become_the_embeddable_map(url, query):
    assert maps_embed_url(url) == EMBED.format(query)


@pytest.mark.parametrize("url", ["https://www.google.com/search?q=maps", "https://example.com/maps/x",
                                 "https://www.google.com/maps", "https://www.openstreetmap.org/#map=15/52.2/0.1"])
def test_other_links_are_unchanged(url):
    assert maps_embed_url(url) is None


def test_the_panel_shows_the_live_map_without_a_screenshot(monkeypatch):
    async def never(*args, **kwargs):
        raise AssertionError("no screenshot, no frame check for a Maps link")

    monkeypatch.setattr(presentation, "capture_screenshot", never)
    monkeypatch.setattr(presentation, "frame_allowed", never)

    async def status(*args, **kwargs):
        return None

    context = SimpleNamespace(restricted=False, status=status)
    preview, files, note = asyncio.run(ShowToUserTool()._webpage(
        {"url": "https://www.google.com/maps/dir/11+Barton+Rd,+Oxford+CB3+9JZ"}, context))
    assert preview == {"preview_kind": "webpage", "source_url": EMBED.format("11+Barton+Rd%2C+Oxford+CB3+9JZ"),
                       "embeddable": True, "screenshot_url": None}
    assert files == [] and note == ""
