"""
read_file of images and PDF pages (T6, engine/tools/files/visual_read.py): an image read by a model with vision comes
back as a picture of the tool result (a downscaled copy within a token budget that follows the context), without
vision the refusal of before; `pages` reads PDF pages (parsing, limits), scanned pages give their image to a vision
model, or a clear note without a renderer / without vision; the context builder sends the picture as the tool
message's image to a vision model only.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.files import visual_read
from engine.tools.files.files import ReadFileTool

BINARY = "ERROR: binary file: use run_python to process it or analyze_image if it is an image"


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

def make_context(services, vision: bool, num_ctx: int = 16384):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    async def get_model(name):
        return ModelInfo(name=name, capabilities=["tools", "vision"] if vision else ["tools"], context_length=65536)

    services.models.get = get_model
    services.settings.ollama.num_ctx = num_ctx
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="m", services=services, emit=emit)


def read(arguments, context):
    return asyncio.run(ReadFileTool().run(arguments, context))


def write_png(path: Path, size=(3000, 2000), colour=(30, 120, 200)) -> Path:
    from PIL import Image, ImageDraw

    image = Image.new("RGB", size, colour)
    ImageDraw.Draw(image).rectangle((10, 10, size[0] // 2, size[1] // 2), fill=(250, 250, 250))
    image.save(path)
    return path


def text_page(writer, text: str) -> None:
    """A page with a real text layer (Helvetica), written with pypdf alone."""
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

    page = writer.add_blank_page(612, 792)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Helvetica")})
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)})})
    stream = DecodedStreamObject()
    stream.set_data(f"BT /F1 14 Tf 72 700 Td ({text}) Tj ET".encode("latin-1"))
    page[NameObject("/Contents")] = writer._add_object(stream)


def write_pdf(path: Path, pages: list[str | None]) -> Path:
    """A PDF whose pages are text (a string) or scans (None: an image only, no text layer)."""
    from PIL import Image
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for index, text in enumerate(pages):
        if text is not None:
            text_page(writer, text)
            continue
        scan = path.with_name(f"scan{index}.pdf")
        Image.new("RGB", (850, 1100), (240, 240, 240)).save(scan)
        writer.append(PdfReader(str(scan)))
    with path.open("wb") as handle:
        writer.write(handle)
    return path


# --------------------------------------------------------------------------- #
# Images
# --------------------------------------------------------------------------- #

def test_image_read_by_a_vision_model_carries_the_downscaled_picture(services, tmp_path):
    context = make_context(services, vision=True, num_ctx=16384)
    source = write_png(tmp_path / "screen.png")
    result = read({"path": str(source)}, context)
    assert result.ok, result.output
    assert str(source) in result.output and "3000x2000 px" in result.output and "attached" in result.output
    assert len(result.images) == 1
    view = result.images[0]
    assert view["kind"] == "model_image" and view["id"] and Path(view["path"]).is_file()
    from PIL import Image

    with Image.open(view["path"]) as shown:
        width, height = shown.size
        assert shown.format == "PNG"
    budget = visual_read.image_token_budget(16384)
    assert width * height <= budget * visual_read.PIXELS_PER_TOKEN and max(width, height) <= visual_read.MAX_IMAGE_SIDE
    assert f"shown at {width}x{height}" in result.output
    assert Path(view["path"]).parent.name == context.conversation_id        # the chat's folder: deleted with it


def test_image_budget_follows_the_context_window(services, tmp_path):
    assert visual_read.image_token_budget(4096) == visual_read.MIN_IMAGE_TOKENS
    assert visual_read.image_token_budget(131072) == visual_read.MAX_IMAGE_TOKENS
    sizes = {}
    for num_ctx in (4096, 65536):
        context = make_context(services, vision=True, num_ctx=num_ctx)
        result = read({"path": str(write_png(tmp_path / f"s{num_ctx}.png"))}, context)
        from PIL import Image

        with Image.open(result.images[0]["path"]) as shown:
            sizes[num_ctx] = shown.size[0] * shown.size[1]
    assert sizes[4096] < sizes[65536]


def test_small_image_is_never_enlarged_and_jpeg_stays_jpeg(services, tmp_path):
    from PIL import Image

    context = make_context(services, vision=True)
    source = tmp_path / "photo.jpg"
    Image.new("RGB", (300, 200), (10, 200, 10)).save(source, "JPEG")
    result = read({"path": str(source)}, context)
    with Image.open(result.images[0]["path"]) as shown:
        assert shown.size == (300, 200) and shown.format == "JPEG"
    assert "shown at" not in result.output


def test_image_without_vision_keeps_the_refusal_of_before(services, tmp_path):
    context = make_context(services, vision=False)
    result = read({"path": str(write_png(tmp_path / "screen.png"))}, context)
    assert not result.ok and result.output == BINARY and not result.images


def test_undecodable_image_is_a_clear_failure(services, tmp_path):
    context = make_context(services, vision=True)
    broken = tmp_path / "broken.png"
    broken.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\0" * 64)
    result = read({"path": str(broken)}, context)
    assert not result.ok and "image not decoded" in result.output


def test_multi_path_read_keeps_every_picture(services, tmp_path):
    context = make_context(services, vision=True)
    tool = ReadFileTool()
    tool.set_multi_path(True)
    (tmp_path / "notes.txt").write_text("hello\n", encoding="utf-8")
    result = asyncio.run(tool.run({"path": str(write_png(tmp_path / "a.png")),
                                   "paths": [str(tmp_path / "notes.txt"), str(write_png(tmp_path / "b.png"))]}, context))
    assert result.ok and len(result.images) == 2 and "hello" in result.output


# --------------------------------------------------------------------------- #
# PDF pages
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("value, pages, images", [
    ("1-3", [1, 2, 3], False), ("2", [2], False), (" 4 - 6 ", [4, 5, 6], False), ("2,4-5", [2, 4, 5], False),
    ("1-2 images", [1, 2], True), ("3 image", [3], True), (7, [7], False), ("1-20", list(range(1, 21)), False),
])
def test_pages_parsing(value, pages, images):
    assert visual_read.parse_pages(value) == (pages, images)


@pytest.mark.parametrize("value", ["", "0", "3-1", "a", "1-", "1-21", "1-15,30-40", "1-1000000", "-2", "1..3"])
def test_bad_pages_are_refused(value):
    with pytest.raises(ValueError):
        visual_read.parse_pages(value)


def test_pdf_pages_give_their_text(services, tmp_path):
    context = make_context(services, vision=False)
    pdf = write_pdf(tmp_path / "doc.pdf", ["First page of the report", "Second page about ports",
                                           "Third page with results"])
    result = read({"path": str(pdf), "pages": "2-3"}, context)
    assert result.ok, result.output
    assert "3 pages" in result.output and "===== page 2 =====" in result.output
    assert "Second page about ports" in result.output and "Third page with results" in result.output
    assert "First page" not in result.output and not result.images


def test_pdf_pages_past_the_end_and_bad_values(services, tmp_path):
    context = make_context(services, vision=False)
    pdf = write_pdf(tmp_path / "doc.pdf", ["Only page of this document"])
    assert "past the end" in read({"path": str(pdf), "pages": "5"}, context).output
    partial = read({"path": str(pdf), "pages": "1-3"}, context)
    assert partial.ok and "pages 2, 3 are past the end" in partial.output
    bad = read({"path": str(pdf), "pages": "1-25"}, context)
    assert not bad.ok and "at most 20 pages" in bad.output
    other = tmp_path / "notes.txt"
    other.write_text("x\n", encoding="utf-8")
    assert "pages is for PDF files only" in read({"path": str(other), "pages": "1"}, context).output


def test_pdf_without_pages_tells_the_model_about_pages(services, tmp_path):
    context = make_context(services, vision=True)
    pdf = tmp_path / "doc.pdf"
    pdf.write_bytes(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n" + b"\0" * 100)
    result = read({"path": str(pdf)}, context)
    assert not result.ok and result.output.startswith(BINARY) and 'pages="1-5"' in result.output


def test_scanned_page_gives_its_image_to_a_vision_model(services, tmp_path, monkeypatch):
    async def fake_render(pdf, page, folder, renderer):
        return write_png(Path(folder) / f"page{page}.png", size=(1700, 2200))

    monkeypatch.setattr(visual_read, "pdf_renderer", lambda: "pdftoppm")
    monkeypatch.setattr(visual_read, "render_page", fake_render)
    context = make_context(services, vision=True)
    pdf = write_pdf(tmp_path / "mixed.pdf", ["A typed page with enough text", None])
    result = read({"path": str(pdf), "pages": "1-2"}, context)
    assert result.ok, result.output
    assert "A typed page with enough text" in result.output
    assert "no text layer (a scanned page): its image is attached" in result.output
    assert len(result.images) == 1 and result.images[0]["kind"] == "model_image"
    asked = read({"path": str(pdf), "pages": "1-2 images"}, context)          # every page's image when asked
    assert len(asked.images) == 2 and "[the page image is attached]" in asked.output


def test_scanned_page_degrades_to_a_note(services, tmp_path, monkeypatch):
    pdf = write_pdf(tmp_path / "scan.pdf", [None])
    monkeypatch.setattr(visual_read, "pdf_renderer", lambda: "")
    no_renderer = read({"path": str(pdf), "pages": "1"}, make_context(services, vision=True))
    assert no_renderer.ok and "pdftoppm" in no_renderer.output and not no_renderer.images
    blind = read({"path": str(pdf), "pages": "1"}, make_context(services, vision=False))
    assert blind.ok and "does not see images" in blind.output and "ocr_document" in blind.output


def test_page_images_are_capped_by_the_context(services, tmp_path, monkeypatch):
    async def fake_render(pdf, page, folder, renderer):
        return write_png(Path(folder) / f"page{page}.png", size=(800, 1000))

    monkeypatch.setattr(visual_read, "pdf_renderer", lambda: "pdftoppm")
    monkeypatch.setattr(visual_read, "render_page", fake_render)
    pdf = write_pdf(tmp_path / "scans.pdf", [None] * 8)
    limit = visual_read.page_image_limit(8192)
    assert 1 <= limit < 8
    result = read({"path": str(pdf), "pages": "1-8"}, make_context(services, vision=True, num_ctx=8192))
    assert len(result.images) == limit and "in another call" in result.output


def test_real_renderer_when_installed(services, tmp_path):
    if not visual_read.pdf_renderer():
        pytest.skip("no PDF renderer installed (pdftoppm / PyMuPDF)")
    result = read({"path": str(write_pdf(tmp_path / "scan.pdf", [None])), "pages": "1"},
                  make_context(services, vision=True))
    assert result.ok and len(result.images) == 1 and Path(result.images[0]["path"]).is_file()


# --------------------------------------------------------------------------- #
# The context builder sends the picture with the tool message
# --------------------------------------------------------------------------- #

def test_builder_sends_tool_pictures_to_a_vision_model_only(services, tmp_path):
    from engine.llm.context.context_builder.builder import ContextBuilder

    view = write_png(tmp_path / "view.png", size=(64, 48))
    stored = {"role": "tool", "content": "Image x.png", "tool_name": "read_file", "seq": 3,
              "attachments": [{"id": "v1", "kind": "model_image", "name": "view.png", "path": str(view)},
                              {"id": "c1", "kind": "choices", "options": ["a"]}]}
    builder = ContextBuilder(8192)
    seeing = ModelInfo(name="v", capabilities=["tools", "vision"])
    blind = ModelInfo(name="b", capabilities=["tools"])
    message = asyncio.run(builder._convert(stored, seeing, set()))
    assert message["role"] == "tool" and len(message["images"]) == 1
    assert asyncio.run(builder._convert(stored, seeing, set())) == message            # the same bytes at every step
    assert "images" not in asyncio.run(builder._convert(stored, blind, set()))
    textual = asyncio.run(builder._convert(stored, ModelInfo(name="t", capabilities=["vision"]), set()))
    assert textual["role"] == "user" and len(textual["images"]) == 1
