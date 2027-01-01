"""
I42 photo formats wired into CarlEgid:

  - uploads: PSD / RAW / EXR / HEIC files are image attachments whatever the system mime database says;
  - the vision path: encode_image sends a JPEG / PNG preview of these files (photos.vision_previews), PNG / JPEG
    files are sent byte for byte as before, and with the setting off the bytes and the prompt notes are identical
    to before; the attachment line says what the model is shown (camera preview, composite, tone map);
  - inspect_file / summarize_document describe them and attach a preview; inside a zip too;
  - analyze_image accepts them (and says it saw the camera preview), fails clearly for HEIC without a decoder;
    edit_image / upscale_image hand ComfyUI a PNG;
  - convert_photo: PNG / JPEG / EXR outputs, PSD layers, never overwriting, the document policy, RAW development
    only with rawpy; keyword-only selection with unrelated prompts byte-identical;
  - GET /api/files/{id}?preview=true: a JPEG / PNG for these formats, other files unchanged;
  - a multi-turn ChatRunner turn where a scripted model inspects a PSD and exports its layers;
  - the web chat asks for the preview of these formats only.
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import shutil
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from tests.unit.formats.photos.test_photos_formats import build_dng, build_heif, gradient, hdr_planes, layered_psd


def make_context(services, conversation_id="photos"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


@pytest.fixture()
def photo_config():
    """Restores the module configuration after a test changes it."""
    from engine.llm.context import context_builder
    from engine.formats.photos import convert

    saved = convert._CONFIG
    context_builder._IMAGE_CACHE.clear()
    convert._NOTES.clear()
    yield convert
    convert._CONFIG = saved
    context_builder._IMAGE_CACHE.clear()
    convert._NOTES.clear()


def dng(tmp_path) -> Path:
    path = tmp_path / "IMG_0001.dng"
    path.write_bytes(build_dng())
    return path


def heic(tmp_path) -> Path:
    path = tmp_path / "IMG_1234.heic"
    path.write_bytes(build_heif())
    return path


def heif_decoder_installed() -> bool:
    try:
        import pillow_heif  # noqa: F401

        return True
    except ImportError:
        return False


# --------------------------------------------------------------------------- #
# Uploads and the vision path
# --------------------------------------------------------------------------- #

def test_uploads_are_image_attachments(services, tmp_path):
    for name in ("a.psd", "b.psb", "c.CR3", "d.dng", "e.arw", "f.raf", "g.rw2", "h.exr", "i.heic", "j.avif", "k.nef"):
        info = services.files.save_bytes("photos", name, b"x")
        assert info["kind"] == "image" and info["mime"].startswith("image/"), (name, info["mime"])


def test_encode_image_sends_a_preview_and_leaves_other_images_alone(tmp_path, photo_config):
    from engine.llm.context.context_builder import encode_image

    psd = layered_psd(tmp_path)
    data = base64.b64decode(encode_image(str(psd)))
    with Image.open(io.BytesIO(data)) as image:
        assert image.format == "JPEG" and image.size == (32, 24)
    raw = base64.b64decode(encode_image(str(dng(tmp_path))))
    with Image.open(io.BytesIO(raw)) as image:
        assert image.size == (96, 64)
    png = tmp_path / "plain.png"
    Image.fromarray(gradient()).save(png)
    assert base64.b64decode(encode_image(str(png))) == png.read_bytes()

    # A HEIC that cannot be decoded (no decoder installed, or no real bitstream): nothing is sent
    assert encode_image(str(heic(tmp_path))) is None

    # Off: the raw bytes, exactly as before the feature
    photo_config._CONFIG = photo_config.PhotoConfig(vision_previews=False)
    from engine.llm.context import context_builder
    context_builder._IMAGE_CACHE.clear()
    assert base64.b64decode(encode_image(str(psd))) == psd.read_bytes()
    assert base64.b64decode(encode_image(str(png))) == png.read_bytes()


def test_attachment_line_says_what_the_model_sees(tmp_path, photo_config):
    from engine.llm.context.context_builder import ContextBuilder

    builder = ContextBuilder(8192)
    psd, raw, png = layered_psd(tmp_path), dng(tmp_path), tmp_path / "p.png"
    Image.fromarray(gradient()).save(png)
    stored = {"role": "user", "content": "look", "attachments": [
        {"id": "1", "kind": "image", "name": "poster.psd", "path": str(psd)},
        {"id": "2", "kind": "image", "name": "IMG_0001.dng", "path": str(raw)},
        {"id": "3", "kind": "image", "name": "p.png", "path": str(png)}]}
    message = asyncio.run(builder._convert_user(dict(stored), {"1", "2", "3"}))
    assert len(message["images"]) == 3
    assert f"[Attached image: poster.psd | path: {psd} | Photoshop PSD 32x24 RGB 8-bit, 2 layers; shown as its composite image]" in message["content"]
    assert "not a development of the RAW sensor data]" in message["content"]
    assert f"[Attached image: p.png | path: {png}]" in message["content"]
    again = asyncio.run(builder._convert_user(dict(stored), {"1", "2", "3"}))
    assert again == message                                              # byte-identical between requests

    photo_config._CONFIG = photo_config.PhotoConfig(vision_previews=False)
    off = asyncio.run(builder._convert_user(dict(stored), {"1", "2", "3"}))
    assert f"[Attached image: poster.psd | path: {psd}]" in off["content"] and "composite" not in off["content"]


# --------------------------------------------------------------------------- #
# inspect_file / summarize_document
# --------------------------------------------------------------------------- #

def test_inspect_file_and_summarize_document(services, tmp_path):
    from engine.formats.photos.exr import write_exr
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    context = make_context(services)
    files = {"psd": layered_psd(tmp_path), "dng": dng(tmp_path),
             "exr": write_exr(tmp_path / "sky.exr", hdr_planes(), "zip", "half"), "heic": heic(tmp_path)}
    expected = {"psd": "Photoshop PSD file poster.psd: 32x24 pixels", "dng": "Adobe DNG camera RAW file",
                "exr": "OpenEXR file sky.exr: 18x20 pixels", "heic": "HEIC image IMG_1234.heic (brand heic)"}
    for tool in (InspectFileTool(), SummarizeDocumentTool()):
        for kind, path in files.items():
            result = asyncio.run(tool.run({"path": str(path)}, context))
            assert result.ok, (tool.name, kind, result.output)
            assert expected[kind] in result.output, (tool.name, kind, result.output)
            if kind == "heic":                     # crafted without a real HEVC bitstream: never decodable
                assert not result.files and "No preview image" in result.output and "pillow-heif" in result.output
            else:
                assert len(result.files) == 1 and Path(result.files[0]).parent.name == "outputs"
    assert "Preview (the camera's embedded JPEG preview" in asyncio.run(
        InspectFileTool().run({"path": str(files["dng"])}, context)).output
    broken = tmp_path / "broken.psd"
    broken.write_bytes(b"8BPS\x00\x09")
    result = asyncio.run(InspectFileTool().run({"path": str(broken)}, context))
    assert not result.ok and "photo file not read" in result.output


def test_inspect_file_reads_a_psd_inside_a_zip(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool

    archive = tmp_path / "art.zip"
    with zipfile.ZipFile(archive, "w") as handle:
        handle.write(layered_psd(tmp_path), "art/poster.psd")
    result = asyncio.run(InspectFileTool().run({"path": str(archive)}, make_context(services)))
    assert "--- art/poster.psd ---" in result.output and "Photoshop PSD file poster.psd" in result.output


# --------------------------------------------------------------------------- #
# Image tools
# --------------------------------------------------------------------------- #

def test_analyze_image_accepts_photo_formats(services, tmp_path, photo_config):
    from engine.tools.media.vision import AnalyzeImageTool

    seen = []

    async def describe_path(path, question):
        from engine.llm.context.context_builder import encode_image

        seen.append(base64.b64decode(encode_image(str(path)))[:3])
        return "A red frame with a blue corner."

    services.vision.describe_path = describe_path
    result = asyncio.run(AnalyzeImageTool().run({"path": str(dng(tmp_path))}, make_context(services)))
    assert result.ok and result.output.startswith("A red frame") and "not a development" in result.output
    assert seen == [b"\xff\xd8\xff"]
    failed = asyncio.run(AnalyzeImageTool().run({"path": str(heic(tmp_path))}, make_context(services)))
    assert not failed.ok and "pillow-heif" in failed.output and len(seen) == 1     # no decoder, or no real bitstream
    png = tmp_path / "p.png"
    Image.fromarray(gradient()).save(png)
    plain = asyncio.run(AnalyzeImageTool().run({"path": str(png)}, make_context(services)))
    assert plain.output == "A red frame with a blue corner."                     # other images: unchanged


def test_edit_and_upscale_image_give_comfyui_a_png(services, tmp_path, monkeypatch):
    from engine.tools.media import image_edit as image_edit_tools

    uploaded = []

    async def fake_workflow(context, workflow, uploads=None):
        for node, path in (uploads or {}).items():
            with Image.open(path) as image:
                uploaded.append((node, Path(path).suffix, image.format, image.size))
        result = tmp_path / f"out{len(uploaded)}.png"
        Image.new("RGB", (8, 8)).save(result)
        return [result]

    monkeypatch.setattr(image_edit_tools, "run_comfy_workflow", fake_workflow)
    psd = layered_psd(tmp_path)
    result = asyncio.run(image_edit_tools.EditImageTool().run({"path": str(psd), "prompt": "a sunset", "region": [0, 0, 50, 50]},
                                                              make_context(services)))
    assert result.ok, result.output
    assert ("11", ".png", "PNG", (32, 24)) in uploaded and ("14", ".png", "PNG", (32, 24)) in uploaded
    result = asyncio.run(image_edit_tools.UpscaleImageTool().run({"path": str(dng(tmp_path))}, make_context(services)))
    assert result.ok and uploaded[-1] == ("1", ".png", "PNG", (96, 64))
    png = tmp_path / "keep.png"
    Image.fromarray(gradient()).save(png)
    asyncio.run(image_edit_tools.UpscaleImageTool().run({"path": str(png)}, make_context(services)))
    assert uploaded[-1] == ("1", ".png", "PNG", (32, 24))


# --------------------------------------------------------------------------- #
# convert_photo
# --------------------------------------------------------------------------- #

def run_convert(services, arguments):
    from engine.tools.media.photos import ConvertPhotoTool

    return asyncio.run(ConvertPhotoTool().run(arguments, make_context(services)))


def test_convert_photo_outputs(services, tmp_path):
    from engine.formats.photos.exr import exr_planes, read_exr

    psd = layered_psd(tmp_path)
    before = psd.read_bytes()
    first = run_convert(services, {"path": str(psd), "layers": True})
    assert first.ok, first.output
    names = [Path(f).name for f in first.files]
    assert names == ["poster.png", "poster_layer01_Logò.png", "poster_layer02_Background.png"]
    assert "Logò ✓: poster_layer01_Logò.png (10x8 at 6,4, multiply, opacity 50%, hidden)" in first.output
    with Image.open(first.files[1]) as layer:
        assert layer.mode == "RGBA" and layer.size == (10, 8)
    second = run_convert(services, {"path": str(psd), "format": "jpg", "max_px": 16})
    assert Path(second.files[0]).name == "poster.jpg"
    with Image.open(second.files[0]) as image:
        assert image.size == (16, 12)
    third = run_convert(services, {"path": str(psd)})
    assert Path(third.files[0]).name == "poster_2.png"                         # never overwrites
    assert psd.read_bytes() == before                                          # the original is untouched

    exr = run_convert(services, {"path": str(psd), "format": "exr"})
    assert exr.ok and "linear half floats" in exr.output
    part = read_exr(Path(exr.files[0]), 1 << 30).parts[0]
    assert part.compression_name == "ZIP" and [c.name for c in part.channels] == ["B", "G", "R"]
    _, planes = exr_planes(Path(exr.files[0]), 1 << 30, 1 << 30)
    assert abs(float(planes["R"][0, 1]) - ((8 / 255 + 0.055) / 1.055) ** 2.4) < 1e-3

    from engine.formats.photos.exr import write_exr
    source = write_exr(tmp_path / "sky.exr", hdr_planes(), "none", "float")
    again = run_convert(services, {"path": str(source), "format": "exr", "exr_compression": "zip"})
    assert again.ok and "A, B, G, R as half floats, zip compression" in again.output

    raw = run_convert(services, {"path": str(dng(tmp_path)), "format": "jpeg"})
    assert raw.ok and "not a development" in raw.output
    fallback = run_convert(services, {"path": str(dng(tmp_path)), "develop": True})
    assert fallback.ok and "not a development" in fallback.output and "full development not possible" in fallback.output
    from engine.formats.photos.raw import rawpy_available
    if rawpy_available():
        from tests.unit.formats.photos.test_photos_formats import build_cfa_dng
        bayer = tmp_path / "bayer.dng"
        bayer.write_bytes(build_cfa_dng())
        developed = run_convert(services, {"path": str(bayer), "develop": True})
        assert developed.ok and "(64x48, full development of the RAW sensor data by rawpy" in developed.output

    png = tmp_path / "p.png"
    Image.fromarray(gradient()).save(png)
    assert not run_convert(services, {"path": str(png)}).ok
    assert not run_convert(services, {"path": str(psd), "format": "bmp"}).ok
    assert not run_convert(services, {"path": str(tmp_path / "missing.psd")}).ok


def test_convert_photo_registration_and_policy(services):
    tool = services.tools.get("convert_photo")
    assert tool is not None and tool.group == "documents"
    assert services.permissions.policy_for("convert_photo") == services.permissions.policy_for("create_document") == "auto"
    assert "not a development" in tool.description and "a.psd" in tool.permission_summary({"path": "a.psd"})


class SameVector:
    async def embed(self, model, texts):
        return [[1.0, 0.0, 0.0] for _ in texts]


def selected(registry, text, conversation_id=None):
    from engine.agents.tool_choice.tool_selector import ToolSelector

    selector = ToolSelector(registry, SameVector(), "embed-model")
    return asyncio.run(selector.select(text, computer_access=True, conversation_id=conversation_id))


@pytest.mark.parametrize("text", ["scrivi una poesia sul mare", "what's the weather tomorrow?", "summarize this pdf report",
                                  "draw a picture of a cat", "the raw data of the experiment is in data.csv",
                                  "edit this photo: make the sky bluer"])
def test_unrelated_turns_send_byte_identical_tools(text):
    from engine.agents.tool_choice.tool_selector import CORE_TOOLS
    from engine.tools.framework.registry import ToolRegistry, default_tools

    assert "convert_photo" not in CORE_TOOLS
    with_tool = selected(ToolRegistry(), text, "c1")
    without = selected(ToolRegistry([t for t in default_tools() if t.name != "convert_photo"]), text, "c1")
    assert "convert_photo" not in [t.name for t in with_tool]
    assert json.dumps([t.schema() for t in with_tool]) == json.dumps([t.schema() for t in without])


@pytest.mark.parametrize("text", ["apri il file poster.psd", "export the Photoshop layers", "converti IMG_1.CR2 in jpeg",
                                  "what is in this .NEF?", "read the EXIF of photo.dng", "tone map render.exr",
                                  "convert my HEIC photos to JPEG", "ho delle foto raw della reflex",
                                  "open this camera raw file", "les calques psd"])
def test_photo_requests_get_the_tool(text):
    from engine.tools.framework.registry import ToolRegistry

    names = [t.name for t in selected(ToolRegistry(), text)]
    assert "convert_photo" in names and "inspect_file" in names


# --------------------------------------------------------------------------- #
# Multi-turn through the ChatRunner
# --------------------------------------------------------------------------- #

def test_chat_turn_where_the_model_inspects_a_psd_and_exports_layers(services, tmp_path):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    psd = layered_psd(tmp_path)

    async def select(*args, **kwargs):
        return [services.tools.get("inspect_file"), services.tools.get("convert_photo")]

    services.tool_selector.select = select

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        fake.scripts = [call("inspect_file", path=str(psd)),
                        {"message": {"content": "It has a hidden Logo layer in a group."}, "done": True}]
        first = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                               message="What layers does poster.psd have?")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        fake.scripts = [call("convert_photo", path=str(psd), layers=True),
                        {"message": {"content": "Exported the composite and both layers as PNG."}, "done": True}]
        second = await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], model=MODEL, language="en",
                                                                message="Export the layers as PNG")))
        await asyncio.gather(*runner._background, return_exceptions=True)
        return conversation, first, second

    conversation, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done"
        assert not [e for e in events if e["type"] == "error"]
    tool_messages = [m for m in services.conversations.list_messages(conversation["id"]) if m["role"] == "tool"]
    assert "Logò ✓: pixel, 10x8 at (6, 4), multiply, opacity 50%, hidden" in tool_messages[0]["content"]
    assert "Layers exported as PNG (2;" in tool_messages[1]["content"]
    attachments = [a.get("name") for m in services.conversations.list_messages(conversation["id"])
                   for a in (m.get("attachments") or [])]
    assert "poster_preview.jpg" in attachments and "poster_layer02_Background.png" in attachments
    second_request = fake.calls[-2]
    assert any("Logò ✓: pixel, 10x8" in str(m.get("content")) for m in second_request)     # earlier result unchanged


# --------------------------------------------------------------------------- #
# The preview route and the web chat
# --------------------------------------------------------------------------- #

@pytest.fixture()
def client(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as test_client:
        yield test_client


def test_real_heic_decoded_when_pillow_heif_is_installed(tmp_path, photo_config):
    from engine.llm.context.context_builder import encode_image
    from engine.formats.photos.convert import describe, preview_image

    pillow_heif = pytest.importorskip("pillow_heif")
    path = tmp_path / "real.heic"
    try:
        pillow_heif.from_pillow(Image.new("RGB", (64, 48), (250, 120, 0))).save(path, quality=90)
    except Exception as exc:                                        # libheif built without an HEVC encoder
        pytest.skip(f"pillow-heif cannot encode HEIC here: {exc}")
    image, note = preview_image(path)
    assert image.size == (64, 48) and "HEIC image decoded" in note
    assert "Pixels decoded with pillow-heif." in describe(path)
    with Image.open(io.BytesIO(base64.b64decode(encode_image(str(path))))) as sent:
        assert sent.format == "JPEG" and sent.size == (64, 48)


def test_preview_route(client, tmp_path):
    response = client.post("/api/auth/register", json={"username": "anna", "password": "segreta123-test-passphrase", "display_name": "anna"})
    headers = {"Authorization": f"Bearer {response.json()['token']}"}
    chat = client.post("/api/conversations", json={}, headers=headers).json()

    def upload(name, data):
        response = client.post("/api/files/upload", data={"conversation_id": chat["id"]}, files={"file": (name, data)},
                               headers=headers)
        assert response.status_code == 200, response.text
        return response.json()

    raw = upload("IMG_0001.dng", build_dng())
    assert raw["kind"] == "image"
    response = client.get(f"/api/files/{raw['id']}?preview=true")
    assert response.status_code == 200 and response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-content-type-options"] == "nosniff"
    with Image.open(io.BytesIO(response.content)) as image:
        assert image.size == (96, 64)
    assert client.get(f"/api/files/{raw['id']}?preview=true").content == response.content       # cached
    original = client.get(f"/api/files/{raw['id']}")
    assert original.content == build_dng()                                                       # without: the file
    assert client.get(f"/api/files/{raw['id']}?preview=true&download=true").content == build_dng()

    buffer = io.BytesIO()
    Image.fromarray(gradient()).save(buffer, "PNG")
    png = upload("p.png", buffer.getvalue())
    assert client.get(f"/api/files/{png['id']}?preview=true").content == buffer.getvalue()
    broken = upload("bad.psd", b"8BPS junk")
    assert client.get(f"/api/files/{broken['id']}?preview=true").content == b"8BPS junk"
    assert client.get("/api/files/ffffffffffffffffffffffffffffffff?preview=true").status_code == 404


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node not available")


@needs_node
def test_web_chat_asks_for_the_preview_of_photo_formats():
    from tests.unit.formats.mesh3d.test_viewer3d_interface import run_node

    out = run_node("""
const { imageSource, isPhotoFileName } = await import("__JS__/utils/photo_files.js");
const { renderAttachment } = await import("__JS__/components/turn_views.js");
const client = { fileUrl: (info, download) => `${info.url}${download ? "?download=true" : ""}` };
const psd = renderAttachment({ id: "a", kind: "image", name: "poster.PSD", url: "/api/files/a" }, client, () => {}, () => {});
const png = renderAttachment({ id: "b", kind: "image", name: "photo.png", url: "/api/files/b" }, client, () => {}, () => {});
console.log(JSON.stringify({
  psd: psd.querySelector("img").getAttribute("src"), png: png.querySelector("img").getAttribute("src"),
  names: ["a.cr2", "b.NEF", "c.exr", "d.heic", "e.jpg", "f.avif", "noext"].map(isPhotoFileName),
  query: imageSource({ name: "x.dng", url: "/f?t=1" }, { fileUrl: (i) => i.url }),
}));
""", with_dom=True)
    assert out["psd"] == "/api/files/a?preview=true" and out["png"] == "/api/files/b"
    assert out["names"] == [True, True, True, True, False, False, False]
    assert out["query"] == "/f?t=1&preview=true"


@needs_node
@pytest.mark.parametrize("name", ["utils/photo_files.js", "components/turn_views.js", "components/preview_renderer.js",
                                  "components/composer.js", "components/image_mask_editor.js"])
def test_javascript_syntax(name):
    import subprocess

    js = Path(__file__).resolve().parents[4] / "interface" / "js" / name
    result = subprocess.run(["node", "--check", str(js)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr


def test_settings_documented():
    from engine.core.settings import PhotoSettings

    text = (Path(__file__).resolve().parents[4] / "config" / "settings.yaml").read_text()
    section = text.split("\nphotos:", 1)[1].split("\n\n", 1)[0]
    for key, value in PhotoSettings().__dict__.items():
        assert f"  {key}: {str(value).lower() if isinstance(value, bool) else value}" in section, key
