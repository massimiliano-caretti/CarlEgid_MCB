"""
The web 3D viewer (interface/js/utils/mesh3d.js, interface/js/components/model3d_viewer.js), run with node:

  - parsers: binary and ASCII STL, a GLB written by CarlEgid (node translations, part names and colours, metres),
    OBJ (quads fanned into triangles, negative indices, o groups);
  - prepareScene: Y-up files turned Z up, metres -> millimetres, flat normals, bounding box and triangle count;
  - camera math: the fitted camera sees the centre of the box in the middle of the view and the whole box inside it,
    orbit keeps the pitch below the poles, zoom stays within its limits, pan moves the target across the view and
    keeps the distance; grid step 1-2-5; wireframe line pairs;
  - the component without WebGL (the fake DOM has none): the PNG preview of the model, no error;
  - the chat: an uploaded or produced mesh attachment gets "Open in 3D viewer" and the create_3d_model card opens the
    viewer preview; other files keep the plain download link;
  - node --check on every touched script.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.interface.test_review_interface import FAKE_DOM

PROJECT_ROOT = Path(__file__).resolve().parents[4]
JS = PROJECT_ROOT / "interface" / "js"
TOUCHED_JS = ["utils/mesh3d.js", "components/model3d_viewer.js", "components/code_canvas.js",
              "components/turn_views.js", "components/chat_view.js"]

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


def run_node(script: str, with_dom: bool = False) -> dict:
    source = ((FAKE_DOM if with_dom else "") + script + "\nprocess.exit(0);\n").replace("__JS__", JS.as_uri())
    result = subprocess.run(["node", "--input-type=module", "-e", source], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


@needs_node
@pytest.mark.parametrize("name", TOUCHED_JS)
def test_javascript_syntax(name):
    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


@needs_node
def test_stl_parsers(tmp_path):
    from engine.formats.mesh3d import scene as sc

    scene = sc.build_scene({"parts": [{"shape": "box", "size": [10, 20, 30], "position": [0, 0, 15]}]})
    binary = sc.write_stl(scene.model(), tmp_path / "cube.stl")
    ascii_stl = tmp_path / "tri.stl"
    ascii_stl.write_text("solid tri\nfacet normal 0 0 1\nouter loop\nvertex 0 0 0\nvertex 4 0 0\nvertex 0 3 1.5e0\n"
                         "endloop\nendfacet\nendsolid tri\n")
    out = run_node(f"""
import {{ readFileSync }} from "node:fs";
const m = await import("__JS__/utils/mesh3d.js");
const load = (p) => {{ const b = readFileSync(p); return b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength); }};
const cube = m.parseSTL(load({json.dumps(str(binary))}));
const tri = m.parseSTL(load({json.dumps(str(ascii_stl))}));
const scene = m.prepareScene(cube);
let bad = null; try {{ m.parseSTL(new TextEncoder().encode("hello world").buffer); }} catch (e) {{ bad = e.message; }}
console.log(JSON.stringify({{ binary: m.isBinarySTL(load({json.dumps(str(binary))})), triangles: scene.triangles,
  bounds: scene.bounds, units: scene.unitsKnown, tri: Array.from(tri.parts[0].positions), name: tri.parts[0].name,
  normalsLength: scene.parts[0].normals.length, positionsLength: scene.parts[0].positions.length, bad,
  size: m.formatSize(scene.bounds) }}));
""")
    assert out["binary"] is True and out["triangles"] == 12 and out["units"] is False
    assert out["bounds"] == {"min": [-5, -10, 0], "max": [5, 10, 30]}
    assert out["size"] == "10 × 20 × 30 mm"
    assert out["tri"] == [0, 0, 0, 4, 0, 0, 0, 3, 1.5] and out["name"] == "tri"
    assert out["normalsLength"] == out["positionsLength"] == 12 * 9
    assert out["bad"] == "not an STL file"


@needs_node
def test_glb_written_by_carlegid_round_trips(tmp_path):
    from engine.formats.mesh3d import scene as sc

    scene = sc.build_scene({"name": "toy", "parts": [
        {"name": "base", "shape": "box", "size": [40, 20, 10], "position": [0, 0, 5], "color": "#ff0000"},
        {"name": "tower", "shape": "box", "size": [10, 10, 30], "position": [10, 0, 25], "color": "#0000ff"}]})
    path = sc.write_glb(scene, tmp_path / "toy.glb", sc.ground_offset(scene))
    out = run_node(f"""
import {{ readFileSync }} from "node:fs";
const m = await import("__JS__/utils/mesh3d.js");
const b = readFileSync({json.dumps(str(path))});
const model = m.parseGLB(b.buffer.slice(b.byteOffset, b.byteOffset + b.byteLength));
const scene = m.prepareScene(model);
console.log(JSON.stringify({{ names: scene.parts.map((p) => p.name), colors: scene.parts.map((p) => p.color.map((c) => Math.round(c * 255))),
  up: model.upAxis, unit: model.unitToMm, bounds: scene.bounds.min.concat(scene.bounds.max).map((v) => Math.round(v * 1000) / 1000),
  units: scene.unitsKnown, triangles: scene.triangles }}));
""")
    assert out["names"] == ["base", "tower"] and out["up"] == "Y" and out["unit"] == 1000 and out["units"] is True
    assert out["colors"] == [[255, 0, 0, 255], [0, 0, 255, 255]]
    assert out["triangles"] == 24
    # Back in Z-up millimetres: the scene on the ground, centred in x and y (ground_offset)
    assert out["bounds"] == [-20, -10, 0, 20, 10, 40]


@needs_node
def test_obj_parser_and_node_matrix():
    out = run_node("""
const m = await import("__JS__/utils/mesh3d.js");
const text = ["# square and triangle", "v 0 0 0", "v 1 0 0", "v 1 1 0", "v 0 1 0", "o square", "f 1/1/1 2/2/2 3 4",
  "o tri", "v 0 0 2", "f -1 -4 -3"].join("\\n");
const model = m.parseOBJ(text);
let empty = null; try { m.parseOBJ("v 0 0 0"); } catch (e) { empty = e.message; }
const moved = m.nodeMatrix({ translation: [1, 2, 3], rotation: [0, 0, Math.SQRT1_2, Math.SQRT1_2], scale: [2, 2, 2] });
const p = m.project(moved, [1, 0, 0]);
console.log(JSON.stringify({ names: model.parts.map((q) => q.name), counts: model.parts.map((q) => q.positions.length / 9),
  tri: Array.from(model.parts[1].positions), empty, p: p.map((v) => Math.round(v * 1e6) / 1e6),
  parser: [m.parserFor("a.STL") !== null, m.parserFor("a.glb") !== null, m.parserFor("a.obj") !== null, m.parserFor("a.3mf")] }));
""")
    assert out["names"] == ["square", "tri"] and out["counts"] == [2, 1]
    assert out["tri"] == [0, 0, 2, 1, 0, 0, 1, 1, 0]          # -1 = the 5th vertex, -4 = the 2nd, -3 = the 3rd
    assert out["empty"] == "the OBJ file has no faces"
    assert out["p"] == [1, 4, 3]          # rotate x by 90 degrees about Z -> y, scale 2, translate (1, 2, 3)
    assert out["parser"] == [True, True, True, None]


@needs_node
def test_camera_math():
    out = run_node("""
const m = await import("__JS__/utils/mesh3d.js");
const bounds = { min: [-50, -40, 0], max: [50, 40, 93] };
const camera = m.fitCamera(bounds, 4 / 3);
const { matrix } = m.viewProjection(camera, 4 / 3);
const centre = m.project(matrix, camera.target);
const corners = [];
for (const x of [-50, 50]) for (const y of [-40, 40]) for (const z of [0, 93]) corners.push(m.project(matrix, [x, y, z]));
const inside = corners.every(([x, y, z]) => Math.abs(x) <= 1 && Math.abs(y) <= 1 && z >= -1 && z <= 1);
const eye = m.eyePosition(camera);
const high = m.orbit({ ...camera, target: [...camera.target] }, 0, 1e6).pitch;
const low = m.orbit({ ...camera, target: [...camera.target] }, 0, -1e6).pitch;
const turned = m.orbit({ ...camera, target: [...camera.target] }, 100, 0).yaw - camera.yaw;
const near = m.zoom({ ...camera }, 1e-9).distance;
const far = m.zoom({ ...camera }, 1e9).distance;
const panned = m.pan({ ...camera, target: [...camera.target] }, 100, 0, 600);
const forward = m.normalize(camera.target.map((v, k) => v - eye[k]));
const shift = panned.target.map((v, k) => v - camera.target[k]);
const along = shift[0] * forward[0] + shift[1] * forward[1] + shift[2] * forward[2];
const before = m.project(matrix, camera.target);
const after = m.project(m.viewProjection(panned, 4 / 3).matrix, camera.target);
console.log(JSON.stringify({ centre: centre.slice(0, 2).map((v) => Math.round(v * 1e6) / 1e6), inside,
  eyeAbove: eye[2] > camera.target[2], eyeFront: eye[1] < camera.target[1],
  high: high * 180 / Math.PI, low: low * 180 / Math.PI, turned, near: near / camera.minDistance, far: far / camera.maxDistance,
  shift: Math.hypot(...shift), along: Math.abs(along), followsPointer: after[0] > before[0], distance: panned.distance === camera.distance,
  steps: [m.niceStep(100), m.niceStep(93), m.niceStep(7), m.niceStep(1200)],
  grid: m.gridLines(bounds).step, wire: m.wireLines(new Float32Array(18)).length }));
""")
    assert out["centre"] == [0, 0] and out["inside"] is True
    assert out["eyeAbove"] and out["eyeFront"]                       # 3/4 view from the front (-Y), above
    assert out["high"] == pytest.approx(89) and out["low"] == pytest.approx(-89)
    assert out["turned"] < 0
    assert out["near"] == pytest.approx(1) and out["far"] == pytest.approx(1)
    assert out["shift"] > 0 and out["along"] < 1e-6 and out["distance"] is True
    assert out["followsPointer"] is True                               # dragged right: the model moves right
    assert out["steps"] == [10, 10, 1, 200] and out["grid"] == 10
    assert out["wire"] == 36                                           # 2 triangles x 3 edges x 2 points x 3


@needs_node
def test_viewer_without_webgl_shows_the_png_preview():
    out = run_node("""
const { Model3DViewer, model3dPreview } = await import("__JS__/components/model3d_viewer.js");
const buffer = new ArrayBuffer(84 + 50);
new DataView(buffer).setUint32(80, 1, true);
const asked = [];
const client = {
  request: async (path) => { asked.push(path); return { arrayBuffer: async () => buffer }; },
  fileUrl: (info, download) => `${info.url}${download ? "?download=true" : ""}`,
};
const preview = model3dPreview({ file_id: "f1", file_name: "house.stl", name: "house", preview_id: "p1" });
const viewer = new Model3DViewer(preview, client);
await tick(); await tick();
const images = walk(viewer.root).filter((n) => n.tagName === "IMG");
viewer.dispose();
console.log(JSON.stringify({ asked, image: images[0]?.attrs.src || images[0]?.src, text: viewer.root.textContent, kind: preview.preview_kind, id: preview.id }));
""", with_dom=True)
    assert out["asked"] == ["/api/files/f1"]                 # STL: parsed in the browser, no conversion asked
    assert out["image"] == "/api/files/p1"
    assert "WebGL" in out["text"] and out["kind"] == "model3d" and out["id"] == "model3d-f1"


@needs_node
def test_viewer_converts_other_formats_on_the_server_and_reports_errors():
    out = run_node("""
const { Model3DViewer } = await import("__JS__/components/model3d_viewer.js");
const asked = [];
const client = {
  request: async (path) => { asked.push(path); throw new Error("Not a 3D mesh file"); },
  fileUrl: (info) => info.url,
};
const viewer = new Model3DViewer({ file_id: "f2", file_name: "part.3mf", title: "part" }, client);
await tick(); await tick();
console.log(JSON.stringify({ asked, text: viewer.root.textContent }));
""", with_dom=True)
    assert out["asked"] == ["/api/files/f2/model.glb"]
    assert "Not a 3D mesh file" in out["text"]


@needs_node
def test_chat_attachments_offer_the_viewer():
    out = run_node("""
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const client = { fileUrl: (info, download) => `${info.url}${download ? "?download=true" : ""}` };
const opened = [];
const onOpen = (preview) => opened.push(preview);
const stl = renderAttachment({ id: "a1", kind: "file", name: "house.stl", url: "/api/files/a1", path: "/x/house.stl" }, client, () => {}, onOpen);
buttonWithText(stl, "Open in 3D viewer").click();
const card = renderAttachment({ id: "c1", kind: "model3d", name: "house", file_id: "g1", file_name: "house.glb", preview_id: "p1" }, client, () => {}, onOpen);
card.click();
const reopened = renderAttachment({ id: "model3d-g1", kind: "preview", preview_kind: "model3d", title: "house", file_id: "g1", file_name: "house.glb" }, client, () => {}, onOpen);
reopened.click();
const pdf = renderAttachment({ id: "a2", kind: "file", name: "report.pdf", url: "/api/files/a2" }, client, () => {}, onOpen);
const noHandler = renderAttachment({ id: "a3", kind: "file", name: "part.obj", url: "/api/files/a3" }, client, () => {});
console.log(JSON.stringify({ opened, cardText: card.textContent, pdfTag: pdf.tagName, noHandlerTag: noHandler.tagName }));
""", with_dom=True)
    first, second, third = out["opened"]
    assert first == {"id": "model3d-a1", "kind": "preview", "preview_kind": "model3d", "title": "house.stl",
                     "file_id": "a1", "file_name": "house.stl", "preview_id": None}
    assert second["file_id"] == "g1" and second["preview_id"] == "p1" and second["title"] == "house"
    assert third["file_id"] == "g1" and third["preview_kind"] == "model3d"
    assert "Open in 3D viewer" in out["cardText"]
    assert out["pdfTag"] == "A" and out["noHandlerTag"] == "A"


@needs_node
def test_canvas_keeps_one_viewer_per_tab_and_frees_it_on_close():
    out = run_node("""
mount("canvas");
const { CodeCanvas } = await import("__JS__/components/code_canvas.js");
const client = { request: async () => { throw new Error("offline"); }, fileUrl: (info) => info.url };
const canvas = new CodeCanvas(client, () => {});
const preview = { id: "model3d-f1", kind: "preview", preview_kind: "model3d", title: "house", file_id: "f1", file_name: "house.stl" };
canvas.openPreview(preview);
const view = canvas.tabs[0].modelView;
canvas.openPreview({ id: "other", kind: "preview", preview_kind: "link", title: "x" });
canvas.activeIndex = 0; canvas.render();
const same = canvas.tabs[0].modelView === view;
canvas.closeTab(0);
console.log(JSON.stringify({ same, disposed: view.disposed, tabs: canvas.tabs.length }));
""", with_dom=True)
    assert out == {"same": True, "disposed": True, "tabs": 1}


# --------------------------------------------------------------------------- #
# Headless Chrome: the real WebGL path (skipped without Chrome; a Chrome without WebGL checks the fallback)
# --------------------------------------------------------------------------- #

CHROME = next((shutil.which(name) for name in ("google-chrome", "chromium", "chromium-browser") if shutil.which(name)), None)

VIEWER_PAGE = """<!doctype html>
<html><head><meta charset="utf-8">
<link rel="stylesheet" href="interface/css/tokens.css"><link rel="stylesheet" href="interface/css/canvas.css">
<style>#host { width: 400px; height: 320px; display: flex; flex-direction: column; }</style>
</head><body><div id="host"></div><pre id="result"></pre>
<script type="module">
const out = { errors: [] };
window.addEventListener("error", (event) => out.errors.push(String(event.message)));
try {
  const { Model3DViewer } = await import("./interface/js/components/model3d_viewer.js");
  const data = await (await fetch("house.glb")).arrayBuffer();
  const client = { request: async () => ({ arrayBuffer: async () => data }), fileUrl: (info) => info.url };
  const viewer = new Model3DViewer({ file_id: "f", file_name: "house.glb", title: "house", preview_id: "p" }, client);
  document.getElementById("host").append(viewer.root);
  for (let i = 0; i < 60 && !viewer.gl && !viewer.root.querySelector("img, .preview-note"); i += 1) {
    await new Promise((resolve) => setTimeout(resolve, 50));
  }
  out.webgl = Boolean(viewer.gl);
  if (viewer.gl) {
    const gl = viewer.gl;
    const count = () => {
      viewer.draw();
      const pixels = new Uint8Array(gl.drawingBufferWidth * gl.drawingBufferHeight * 4);
      gl.readPixels(0, 0, gl.drawingBufferWidth, gl.drawingBufferHeight, gl.RGBA, gl.UNSIGNED_BYTE, pixels);
      let painted = 0; let red = 0;
      for (let i = 0; i < pixels.length; i += 4) {
        if (pixels[i + 3] > 200) painted += 1;
        if (pixels[i + 3] > 200 && pixels[i] > 120 && pixels[i + 1] < 90 && pixels[i + 2] < 90) red += 1;
      }
      return { painted, red };
    };
    out.first = count();
    viewer.partList.querySelectorAll("input")[5].click();       // hide the roof (part 6): no red left
    out.noRoof = count();
    viewer.toggleWireframe();
    out.wire = count();
    out.wireframe = viewer.wireframe;
    out.status = viewer.status.textContent;
    out.parts = viewer.partList.querySelectorAll("input").length;
    out.glError = gl.getError();
  } else {
    out.text = viewer.root.textContent;
    out.image = Boolean(viewer.root.querySelector("img"));
  }
} catch (error) {
  out.errors.push(String((error && error.stack) || error));
}
document.getElementById("result").textContent = JSON.stringify(out);
</script></body></html>
"""


@pytest.mark.skipif(CHROME is None, reason="Chrome/Chromium not installed")
def test_viewer_draws_the_house_in_a_real_browser(tmp_path):
    import html
    import threading
    from functools import partial
    from http.server import ThreadingHTTPServer

    from engine.formats.mesh3d import scene as sc
    from tests.interface.test_review_interface import _QuietHandler
    from tests.unit.formats.mesh3d.test_viewer3d_wall_house import HOUSE

    scene = sc.build_scene(HOUSE)
    sc.write_glb(scene, tmp_path / "house.glb", sc.ground_offset(scene))
    (tmp_path / "interface").symlink_to(PROJECT_ROOT / "interface", target_is_directory=True)
    (tmp_path / "page.html").write_text(VIEWER_PAGE, encoding="utf-8")
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_QuietHandler, directory=str(tmp_path)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/page.html"
        result = subprocess.run([CHROME, "--headless=new", "--no-sandbox", "--no-first-run", "--use-angle=swiftshader",
                                 "--enable-unsafe-swiftshader", f"--user-data-dir={tmp_path / 'profile'}",
                                 "--virtual-time-budget=8000", "--dump-dom", url], capture_output=True, text=True, timeout=120)
    finally:
        server.shutdown()
    marker = '<pre id="result">'
    assert marker in result.stdout, result.stderr[-2000:]
    out = json.loads(html.unescape(result.stdout.split(marker, 1)[1].split("</pre>", 1)[0]))
    assert out["errors"] == []
    if not out["webgl"]:                        # a Chrome without any WebGL: the fallback, without errors
        assert out["image"] and "WebGL" in out["text"]
        return
    assert out["glError"] == 0
    assert out["parts"] == 7 and out["wireframe"] is True
    assert "106 × 86 × 98 mm" in out["status"]                # chimney top at 98
    assert out["first"]["painted"] > 5000 and out["first"]["red"] > 500           # the red roof is on screen
    assert out["noRoof"]["red"] < out["first"]["red"] / 20                         # hidden by its switch
    assert out["wire"]["painted"] >= out["noRoof"]["painted"]
