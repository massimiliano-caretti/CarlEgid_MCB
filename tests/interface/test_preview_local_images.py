"""
The preview panel and local images (interface/js/components/preview_renderer.js), the panel side of
tests/unit/tools/orchestration/test_show_local_images.py:

  - a raw local path (plain, file://, %-encoded) is still never used as an image address, but the card / gallery item
    shows a visible "Image not available" placeholder instead of an empty image; an image that fails to load becomes
    the same placeholder; a served /api/files/<id> image is an <img> with the engine's address;
  - a card linking a served file (/api/...) opens it; a javascript: link is never one;
  - a card without image (a poem) shows its whole text (preview-card-text, not the 3-line clamped description).
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

SETUP = """
const { renderPreview } = await import("__JS__/components/preview_renderer.js");
const client = { withToken: (u) => u + "?token=t", url: (u) => "http://engine" + u };
const nodes = (root, tag) => walk(root).filter((n) => n.tagName === tag);
const withClass = (root, name) => walk(root).filter((n) => n._cls && n._cls.has(name));
"""


@needs_node
def test_preview_renderer_syntax():
    result = subprocess.run(["node", "--check", str(JS / "components/preview_renderer.js")], capture_output=True,
                            text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_a_local_path_shows_a_visible_placeholder_never_an_empty_image():
    out = run_node(SETUP + """
const local = ["/home/me/PYTHON%20CODE/outputs/image_00019_.png", "file:///home/me/a.png", "/home/me/My Pictures/b.png"];
const cards = renderPreview({ preview_kind: "cards", items: local.map((image) => ({ title: "Self-portrait", image })) }, client, () => {});
const gallery = renderPreview({ preview_kind: "images", items: local.map((url) => ({ url, caption: "c" })) }, client, () => {});
const served = renderPreview({ preview_kind: "cards", items: [{ title: "ok", image: "/api/files/abc" }] }, client, () => {});
const img = nodes(served, "IMG")[0];
img.dispatchEvent({ type: "error" });                                    // the served image fails to load
console.log(JSON.stringify({
  cardImages: nodes(cards, "IMG").length, cardPlaceholders: withClass(cards, "preview-image-missing").map((n) => n.textContent),
  galleryImages: nodes(gallery, "IMG").length, galleryPlaceholders: withClass(gallery, "preview-image-missing").length,
  servedSrc: img.getAttribute("src"), afterError: withClass(served, "preview-image-missing").length, imgLeft: nodes(served, "IMG").length,
}));
""")
    assert out["cardImages"] == 0 and out["cardPlaceholders"] == ["Image not available"] * 3
    assert out["galleryImages"] == 0 and out["galleryPlaceholders"] == 3
    assert out["servedSrc"] == "http://engine/api/files/abc?token=t"
    assert out["afterError"] == 1 and out["imgLeft"] == 0


@needs_node
def test_card_links_and_a_written_work_shown_whole():
    out = run_node(SETUP + """
const poem = "First line\\nSecond line\\nThird line\\nFourth line\\nFifth line";
const view = renderPreview({ preview_kind: "cards", items: [
  { title: "Autumn", description: poem },
  { title: "Listing", image: "https://example.org/p.jpg", description: "short", url: "https://example.org/x" },
  { title: "Page", url: "/api/files/page1" },
  { title: "Bad", url: "javascript:alert(1)" },
] }, client, () => {});
const cards = withClass(view, "preview-card");
console.log(JSON.stringify({
  text: withClass(cards[0], "preview-card-text").map((n) => n.textContent),
  clamped: withClass(cards[0], "preview-card-description").length,
  listingDescription: withClass(cards[1], "preview-card-description").length,
  hrefs: cards.map((c) => c.getAttribute("href")),
}));
""")
    assert out["text"] == ["First line\nSecond line\nThird line\nFourth line\nFifth line"] and out["clamped"] == 0
    assert out["listingDescription"] == 1
    assert out["hrefs"] == [None, "https://example.org/x", "http://engine/api/files/page1?token=t", None]
