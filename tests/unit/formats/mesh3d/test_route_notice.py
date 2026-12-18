"""
What the user is told about a generated 3D mesh (engine/formats/mesh3d/route_notice.py, TODO_LIST OBJ-5):

  - the three routes are named apart (procedural builder, generated code, photographic reconstruction), each with its
    own notice, none of them a measurement; the photo's notice is the strongest (invented, not measured, unseen sides);
  - the routes are the AI mark's routes, and the web page has the same three notices (model3d_viewer.js), translated;
  - create_3d_model's result carries the builder's notice and its 3D card the route;
  - in the page: the card and the viewer show the route's notice, a file the user gave shows none;
  - the manual (docs/manual/3d-objects.md) says the same: the three routes, invented geometry and not a measurement,
    the likeness guard asked per request with nothing remembered; the manual index links it.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from engine.formats.mesh3d import route_notice
from engine.storage import ai_mark_3d

ROOT = Path(__file__).resolve().parents[4]
VIEWER_JS = ROOT / "interface" / "js" / "components" / "model3d_viewer.js"
MANUAL = ROOT / "docs" / "manual" / "3d-objects.md"
needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def _page_notices() -> dict[str, str]:
    block = VIEWER_JS.read_text(encoding="utf-8").split("const ROUTE_NOTICES = {", 1)[1].split("};", 1)[0]
    return dict(re.findall(r'(\w+): mark\("([^"]+)"\)', block))


def test_three_routes_named_apart_none_a_measurement():
    assert set(route_notice.NOTICES) == set(route_notice.ROUTE_NAMES) == set(ai_mark_3d.ROUTES)
    names = set()
    for route, text in route_notice.NOTICES.items():
        name = route_notice.ROUTE_NAMES[route]
        assert f"(route: {name})" in text and "AI-generated mark" in text
        assert re.search(r"not a measurement|NOT MEASURED", text)
        names.add(name)
    assert len(names) == 3
    photo = route_notice.notice("photo")
    assert "INVENTED, NOT MEASURED" in photo and "guesses" in photo and "real person" in photo and "say it in full" in photo
    assert route_notice.notice("unknown") == route_notice.notice("library")


def test_the_page_has_the_same_three_notices_in_every_language():
    page = _page_notices()
    assert set(page) == set(ai_mark_3d.ROUTES)
    assert page["photo"].startswith("Photographic reconstruction: invented geometry, not a measurement")
    assert page["library"].startswith("Procedural builder") and page["code"].startswith("Generated code")
    for catalog in sorted((ROOT / "interface" / "i18n").glob("*.json")):
        if catalog.stem == "keys":
            continue
        entries = json.loads(catalog.read_text(encoding="utf-8"))
        assert all(entries.get(text) for text in page.values()), catalog.name


def test_create_3d_model_names_its_route(services):
    from tests.unit.formats.mesh3d.test_media3d_model_tool import CUBE, run_tool

    result, _ = run_tool(services, {"scene": CUBE, "formats": ["stl", "glb"]})
    assert result.ok and route_notice.notice("library") in result.output
    card = (result.cards or [result.preview])[0]
    assert card["route"] == "library"


@needs_node
def test_the_card_and_the_viewer_show_the_routes_notice():
    from tests.unit.formats.mesh3d.test_viewer3d_interface import run_node

    out = run_node("""
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const { Model3DViewer, model3dPreview, routeNotice } = await import("__JS__/components/model3d_viewer.js");
const client = { fileUrl: (info) => info.url, request: async () => { throw new Error("offline"); } };
const opened = [];
const photo = renderAttachment({ id: "c1", kind: "model3d", name: "vase", file_id: "g1", file_name: "vase.glb", route: "photo" }, client, () => {}, (p) => opened.push(p));
const given = renderAttachment({ id: "c2", kind: "model3d", name: "part", file_id: "g2", file_name: "part.glb" }, client, () => {}, () => {});
photo.click();
const viewer = new Model3DViewer(opened[0], client);
await tick();
console.log(JSON.stringify({ photo: photo.textContent, given: given.textContent, route: opened[0].route,
  viewer: viewer.root.textContent, none: routeNotice({}), unknown: model3dPreview({ file_id: "x", route: "other" }).route || null,
  cls: walk(photo).filter((n) => String(n.className || "").includes("model3d-route-photo")).length }));
viewer.dispose();
""", with_dom=True)
    assert "invented geometry, not a measurement" in out["photo"] and out["cls"] == 1
    assert "not a measurement" not in out["given"]                       # a file the user gave: no route, no notice
    assert out["route"] == "photo" and "invented geometry" in out["viewer"]
    assert out["none"] is None and out["unknown"] is None


def test_the_manual_says_it_and_is_linked():
    text = MANUAL.read_text(encoding="utf-8")
    for words in ("Procedural builder", "Generated code", "Photographic reconstruction",
                  "photographic reconstruction is invented geometry, not a measurement", "AI-generated mark",
                  "Nothing is remembered", "no \"always allow\"", "refused by default", "SHA-256"):
        assert words in text, words
    assert route_notice.ROUTE_NAMES["photo"] in text.lower() and "(`library`)" in text and "(`photo`)" in text
    assert "(3d-objects.md)" in (ROOT / "docs" / "manual" / "README.md").read_text(encoding="utf-8")
    assert "manual/3d-objects.md" in (ROOT / "docs" / "SCENE3D.md").read_text(encoding="utf-8")
