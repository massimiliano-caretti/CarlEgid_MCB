"""
I54 other graphics formats (engine/formats/graphics: fonts, palettes, icons, animation, lottie, vector; convert_graphic):

  - fonts: a TrueType / OpenType file's names, weight, embedding, glyphs, cmap, scripts covered, features; WOFF
    unpacked in the engine; WOFF2 through fontTools in the agent's Python (skipped without it); a collection; the
    sample sheet; convert to ttf / sample;
  - palettes: GIMP .gpl, Photoshop .aco (v1 + v2 names, CMYK), Adobe .ase (groups, RGB / CMYK / Lab / Gray) read,
    written and read back; from colours and from an image; swatches;
  - icons: .ico and .icns written and read (entries, sizes, PNG-compressed 256);
  - animations: GIF / APNG / animated WebP created, frames and timing read, frames exported; multi-page TIFF;
  - Lottie: description, frames drawn (animated position, fill, group transform), .lottie zip, GIF made;
  - Illustrator (PDF-based: pages, metadata, picture through pdftoppm, the PDF extracted) and EPS (DSC comments,
    Ghostscript when installed, the TIFF preview of a DOS EPS when it is off);
  - JPEG XL converted and read (pillow-jxl-plugin, skipped when missing);
  - inspect_file on each family; upload descriptions; summarize_document leaves raster scans to the document reader.
"""

from __future__ import annotations

import asyncio
import io
import json
import shutil
import struct
import zipfile
import zlib
from pathlib import Path

import pytest
from PIL import Image

from engine.formats.graphics import GraphicsError, animation, fonts, graphic_family, icons, lottie, palettes, vector

AGENT_PYTHON = Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python"


def make_context(services, conversation_id="graphics-formats"):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def convert(services, arguments, conversation_id="graphics-formats"):
    from engine.tools.media.graphics import ConvertGraphicTool

    return asyncio.run(ConvertGraphicTool().run(arguments, make_context(services, conversation_id)))


def system_font() -> Path | None:
    from PIL import ImageFont

    for name in ("DejaVuSans.ttf", "LiberationSans-Regular.ttf", "FreeSans.ttf", "Arial.ttf"):
        try:
            return Path(ImageFont.truetype(name, 10).path)
        except OSError:
            continue
    return None


FONT = system_font()
needs_font = pytest.mark.skipif(FONT is None, reason="no TrueType font on this computer")


def to_woff(sfnt: bytes) -> bytes:
    """A WOFF 1 file of an sfnt (every table zlib-compressed), as the web tools write it."""
    _version, count = struct.unpack_from(">IH", sfnt, 0)
    records = [struct.unpack_from(">4sIII", sfnt, 12 + 16 * i) for i in range(count)]
    directory, body = b"", b""
    offset = 44 + 20 * count
    for tag, checksum, start, length in records:
        raw = sfnt[start:start + length]
        packed = zlib.compress(raw)
        if len(packed) >= length:
            packed = raw
        directory += struct.pack(">4sIIII", tag, offset + len(body), len(packed), length, checksum)
        body += packed + b"\x00" * ((4 - len(packed) % 4) % 4)
    header = struct.pack(">4sIIHHIHHIIIII", b"wOFF", struct.unpack_from(">I", sfnt, 0)[0], 44 + len(directory) + len(body),
                         count, 0, len(sfnt), 1, 0, 0, 0, 0, 0, 0)
    return header + directory + body


# --------------------------------------------------------------------------- #
# Fonts
# --------------------------------------------------------------------------- #

@needs_font
def test_font_metadata_scripts_and_woff(tmp_path):
    font = fonts.read_font(FONT)
    info = font.fonts[0]
    assert info.glyphs > 100 and ord("A") in info.characters and info.names.get("family")
    assert info.outlines == "TrueType" and info.units_per_em > 0
    covered = {name for name, share, _ in fonts.coverage(info.characters) if share >= fonts.COVERED}
    assert "Latin" in covered
    text = fonts.describe(FONT, font)
    assert "embedding:" in text and "scripts: Latin" in text
    woff = tmp_path / "web.woff"
    woff.write_bytes(to_woff(FONT.read_bytes()))
    unpacked = fonts.read_font(woff)
    assert unpacked.kind == "woff" and unpacked.fonts[0].glyphs == info.glyphs
    assert unpacked.fonts[0].container.startswith("WOFF") and len(unpacked.fonts[0].characters) == len(info.characters)
    sheet = fonts.sample_sheet(unpacked)
    assert sheet.width == fonts.SHEET_WIDTH and sheet.height > 500
    assert fonts.short_description(woff).startswith(f"font {info.display_name}")
    broken = tmp_path / "broken.ttf"
    broken.write_bytes(b"\x00\x01\x00\x00\x00\x05" + b"\x00" * 10)
    with pytest.raises(GraphicsError):
        fonts.read_font(broken)


@needs_font
def test_font_collection(tmp_path):
    data = FONT.read_bytes()
    collection = struct.pack(">4sHHI", b"ttcf", 1, 0, 2) + struct.pack(">II", 20, 20)
    # both entries point at a copy of the font whose table offsets are shifted by the collection header
    count = struct.unpack_from(">H", data, 4)[0]
    shifted = bytearray(data)
    for i in range(count):
        tag, checksum, start, length = struct.unpack_from(">4sIII", data, 12 + 16 * i)
        struct.pack_into(">4sIII", shifted, 12 + 16 * i, tag, checksum, start + 20, length)
    path = tmp_path / "pair.ttc"
    path.write_bytes(collection + bytes(shifted))
    font = fonts.read_font(path)
    assert font.kind == "collection" and len(font.fonts) == 2 and font.fonts[1].index == 1
    assert "Font collection pair.ttc: 2 fonts" in fonts.describe(path, font)


@pytest.mark.skipif(not AGENT_PYTHON.exists(), reason="the agent's Python is not on this computer")
@needs_font
def test_woff2_through_the_agent_python(tmp_path):
    import subprocess

    target = tmp_path / "web.woff2"
    made = subprocess.run([str(AGENT_PYTHON), "-c", "import sys; from fontTools.ttLib import TTFont; f = TTFont(sys.argv[1]); "
                           "f.flavor = 'woff2'; f.save(sys.argv[2])", str(FONT), str(target)], capture_output=True)
    if made.returncode != 0:
        pytest.skip("fontTools / brotli not in the agent's Python")
    header_only = fonts.read_font(target)
    assert header_only.kind == "woff2" and not header_only.fonts and header_only.woff2_header["tables"] > 5
    full = fonts.read_font(target, AGENT_PYTHON)
    assert full.fonts[0].container.startswith("WOFF2") and full.fonts[0].glyphs > 100


@needs_font
def test_convert_font_to_sample_and_ttf(services, tmp_path):
    woff = tmp_path / "web.woff"
    woff.write_bytes(to_woff(FONT.read_bytes()))
    sample = convert(services, {"path": str(woff), "format": "sample", "text": "Hello CarlEgid"})
    assert sample.ok and Path(sample.files[0]).suffix == ".png"
    ttf = convert(services, {"path": str(woff), "format": "ttf"})
    assert ttf.ok and Path(ttf.files[0]).read_bytes()[:4] == b"\x00\x01\x00\x00"
    again = convert(services, {"path": str(FONT), "format": "ttf"})
    assert not again.ok and "already TrueType" in again.output


# --------------------------------------------------------------------------- #
# Palettes
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("fmt", ["gpl", "aco", "ase"])
def test_palettes_round_trip(tmp_path, fmt):
    palette = palettes.palette_from_colours(["#ff0000", [0, 128, 255], "white"], "Brand", ["Red", "Sky", "Paper"])
    path = tmp_path / f"brand.{fmt}"
    path.write_bytes(palettes.write_palette(palette, fmt))
    back = palettes.read_palette(path)
    assert [s.rgb for s in back.swatches] == [(255, 0, 0), (0, 128, 255), (255, 255, 255)]
    assert [s.name for s in back.swatches] == ["Red", "Sky", "Paper"]
    assert "#0080ff Sky" in palettes.describe(path, back)


def test_palette_models_cmyk_lab_gray(tmp_path):
    def ase_colour(name, model, values, kind=2):
        encoded = name.encode("utf-16-be") + b"\x00\x00"
        payload = struct.pack(">H", len(encoded) // 2) + encoded + model + struct.pack(f">{len(values)}f", *values)
        payload += struct.pack(">H", kind)
        return struct.pack(">HI", 1, len(payload)) + payload

    group = "Inks".encode("utf-16-be") + b"\x00\x00"
    blocks = [struct.pack(">HI", 0xC001, len(group) + 2) + struct.pack(">H", len(group) // 2) + group,
              ase_colour("Cyan", b"CMYK", (1, 0, 0, 0), 1), struct.pack(">HI", 0xC002, 0),
              ase_colour("White", b"LAB ", (1.0, 0, 0)), ase_colour("Mid", b"Gray", (0.5,))]
    path = tmp_path / "inks.ase"
    path.write_bytes(b"ASEF" + struct.pack(">HHI", 1, 0, len(blocks)) + b"".join(blocks))
    palette = palettes.read_palette(path)
    cyan, white, mid = palette.swatches
    assert cyan.rgb == (0, 255, 255) and cyan.group == "Inks" and cyan.kind == "spot"
    assert all(abs(v - 255) <= 2 for v in white.rgb) and mid.rgb == (128, 128, 128)
    assert "no ICC colour management" in palettes.describe(path, palette)
    aco = tmp_path / "cmyk.aco"
    aco.write_bytes(struct.pack(">HH", 1, 1) + struct.pack(">5H", 2, 0, 65535, 65535, 65535))     # 100% cyan
    assert palettes.read_palette(aco).swatches[0].rgb == (0, 255, 255)
    with pytest.raises(GraphicsError):
        palettes.read_palette(tmp_path / "x.gpl") if (tmp_path / "x.gpl").write_text("not a palette") else None


def test_convert_palettes_from_colours_and_images(services, tmp_path):
    made = convert(services, {"colours": ["#112233", "#445566"], "format": "ase", "filename": "pair"})
    assert made.ok and palettes.read_palette(Path(made.files[0])).swatches[1].rgb == (0x44, 0x55, 0x66)
    picture = tmp_path / "flag.png"
    image = Image.new("RGB", (60, 20), (255, 0, 0))
    image.paste((0, 0, 255), (30, 0, 60, 20))
    image.save(picture)
    extracted = convert(services, {"path": str(picture), "format": "gpl", "count": 2})
    assert extracted.ok
    assert {s.rgb for s in palettes.read_palette(Path(extracted.files[0])).swatches} == {(255, 0, 0), (0, 0, 255)}
    swatches = convert(services, {"path": extracted.files[0], "format": "png"})
    assert swatches.ok and "swatches" in swatches.output


# --------------------------------------------------------------------------- #
# Icons
# --------------------------------------------------------------------------- #

def test_ico_and_icns_written_and_read(tmp_path):
    picture = Image.new("RGBA", (300, 200), (255, 0, 0, 255))
    ico = tmp_path / "app.ico"
    assert icons.write_icon(picture, ico, "ico", [16, 32, 256]) == [16, 32, 256]
    info = icons.read_icon(ico)
    assert info.format == "Windows icon" and sorted(e.width for e in info.entries) == [16, 32, 256]
    assert {e.width: e.encoding for e in info.entries}[256] == "PNG"
    images = icons.icon_images(ico)
    assert images[0].size == (256, 256) and images[0].getpixel((128, 128)) == (255, 0, 0, 255)
    assert images[0].getpixel((128, 5))[3] == 0                         # padded to a square, transparently
    icns = tmp_path / "app.icns"
    icons.write_icon(picture, icns, "icns")
    mac = icons.read_icon(icns)
    assert mac.format == "Apple icns" and max(e.width for e in mac.entries) >= 512
    assert icons.icon_images(icns)[0].width >= 512
    assert "sizes 16, 32, 256" in icons.short_description(ico)


# --------------------------------------------------------------------------- #
# Animations and pages
# --------------------------------------------------------------------------- #

def frames_rgb(count=4, size=(40, 30)):
    colours = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255)]
    return [Image.new("RGBA", size, colours[i % len(colours)] + (255,)) for i in range(count)]


@pytest.mark.parametrize("fmt, suffix", [("gif", ".gif"), ("apng", ".png"), ("webp", ".webp")])
def test_animations_written_and_read(tmp_path, fmt, suffix):
    target = tmp_path / f"anim{suffix}"
    animation.write_animation(frames_rgb(), target, fmt, [100, 200, 100, 200], loop=0)
    assert graphic_family(target) == "animation"
    info = animation.read_multi(target)
    assert info.frame_count == 4 and info.duration_ms == 600 and (info.width, info.height) == (40, 30)
    images = animation.frames(target)
    assert len(images) == 4 and images[1].getpixel((5, 5))[1] > 200 and images[1].getpixel((5, 5))[0] < 60
    text = animation.describe(target, info)
    assert "4 frames, 0.60 s, loops forever" in text


def test_gif_transparency_and_tiff_pages(tmp_path):
    clear = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    clear.paste((255, 0, 0, 255), (0, 0, 5, 10))
    gif = tmp_path / "t.gif"
    animation.write_animation([clear, clear], gif, "gif", 50)
    first = animation.frames(gif)[0]
    assert first.getpixel((8, 5))[3] == 0 and first.getpixel((2, 5))[:3] == (255, 0, 0)
    tiff = tmp_path / "scan.tif"
    animation.write_pages(frames_rgb(3), tiff)
    info = animation.read_multi(tiff)
    assert info.format == "TIFF" and info.frame_count == 3 and "Deflate compression" in info.frames[0].extra
    assert "TIFF 40x30" in animation.short_description(tiff) and "3 pages" in animation.short_description(tiff)
    assert graphic_family(tmp_path / "plain.png") is None


def test_convert_animations(services, tmp_path):
    paths = []
    for index, picture in enumerate(frames_rgb(3)):
        paths.append(tmp_path / f"f{index}.png")
        picture.save(paths[-1])
    gif = convert(services, {"paths": [str(p) for p in paths], "format": "gif", "fps": 5})
    assert gif.ok and animation.read_multi(Path(gif.files[0])).duration_ms == 600
    exported = convert(services, {"path": gif.files[0], "format": "frames"})
    assert exported.ok and len(exported.files) == 3
    apng = convert(services, {"path": gif.files[0], "format": "apng"})
    assert apng.ok and animation.read_multi(Path(apng.files[0])).format == "APNG"
    second = convert(services, {"path": gif.files[0], "format": "png", "frame": 2})
    assert second.ok and Image.open(second.files[0]).convert("RGB").getpixel((1, 1))[1] > 200
    pages = convert(services, {"paths": [str(p) for p in paths], "format": "tiff"})
    assert pages.ok and animation.read_multi(Path(pages.files[0])).frame_count == 3


# --------------------------------------------------------------------------- #
# Lottie
# --------------------------------------------------------------------------- #

LOTTIE = {
    "v": "5.7.4", "fr": 10, "ip": 0, "op": 20, "w": 100, "h": 100, "nm": "Ball",
    "layers": [
        {"ty": 4, "nm": "ball", "ind": 1, "ip": 0, "op": 20, "st": 0,
         "ks": {"p": {"a": 1, "k": [{"t": 0, "s": [20, 50]}, {"t": 19, "s": [80, 50]}]}, "a": {"a": 0, "k": [0, 0]},
                "s": {"a": 0, "k": [100, 100]}, "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100}},
         "shapes": [{"ty": "gr", "it": [
             {"ty": "el", "p": {"a": 0, "k": [0, 0]}, "s": {"a": 0, "k": [20, 20]}},
             {"ty": "fl", "c": {"a": 0, "k": [1, 0, 0, 1]}, "o": {"a": 0, "k": 100}},
             {"ty": "tr", "p": {"a": 0, "k": [0, 0]}, "a": {"a": 0, "k": [0, 0]}, "s": {"a": 0, "k": [100, 100]},
              "r": {"a": 0, "k": 0}, "o": {"a": 0, "k": 100}}]}]},
        {"ty": 1, "nm": "background", "ind": 2, "ip": 0, "op": 20, "sc": "#0000ff", "sw": 100, "sh": 100,
         "ks": {"p": {"a": 0, "k": [0, 0]}}},
        {"ty": 5, "nm": "caption", "ind": 3, "ip": 0, "op": 20, "ks": {}},
    ],
}


def test_lottie_description_and_frames(tmp_path):
    path = tmp_path / "ball.json"
    path.write_text(json.dumps(LOTTIE))
    assert graphic_family(path) == "lottie"
    movie = lottie.read_lottie(path)
    text = lottie.describe(path, movie)
    assert "100x100, 10 fps, frames 0-20 (20 frames, 2.00 s)" in text and "text layers" in text
    first, last = lottie.render_frame(movie, 0), lottie.render_frame(movie, 19)
    assert first.getpixel((20, 50))[:3] == (255, 0, 0) and first.getpixel((80, 50))[:3] == (0, 0, 255)
    assert last.getpixel((80, 50))[:3] == (255, 0, 0) and last.getpixel((20, 50))[:3] == (0, 0, 255)
    dotlottie = tmp_path / "ball.lottie"
    with zipfile.ZipFile(dotlottie, "w") as archive:
        archive.writestr("manifest.json", "{}")
        archive.writestr("animations/ball.json", json.dumps(LOTTIE))
    assert lottie.read_lottie(dotlottie).container.startswith("dotLottie")
    other = tmp_path / "settings.json"
    other.write_text('{"theme": "dark"}')
    assert graphic_family(other) is None


def test_convert_lottie_to_gif(services, tmp_path):
    path = tmp_path / "ball.json"
    path.write_text(json.dumps(LOTTIE))
    result = convert(services, {"path": str(path), "format": "gif", "max_px": 64})
    assert result.ok, result.output
    info = animation.read_multi(Path(result.files[0]))
    assert info.frame_count == 20 and info.width == 64 and "Not drawn: text layers" in result.output


# --------------------------------------------------------------------------- #
# Illustrator, EPS, JPEG XL
# --------------------------------------------------------------------------- #

def make_ai(tmp_path) -> Path:
    path = tmp_path / "poster.ai"
    buffer = io.BytesIO()
    Image.new("RGB", (200, 100), (0, 128, 0)).save(buffer, "PDF", title="Poster", resolution=72)
    path.write_bytes(buffer.getvalue())
    return path


def test_pdf_based_illustrator(services, tmp_path):
    path = make_ai(tmp_path)
    info = vector.read_vector(path)
    assert info.kind == "PDF-based Illustrator" and info.pages == 1 and info.page_sizes[0] == (200, 100)
    assert "Title: Poster" in vector.describe(path, info)
    pdf = convert(services, {"path": str(path), "format": "pdf"})
    assert pdf.ok and Path(pdf.files[0]).read_bytes().startswith(b"%PDF-")
    if shutil.which("pdftoppm"):
        image, note = vector.render(path, 1, 400)
        assert all(abs(a - b) <= 2 for a, b in zip(image.getpixel((10, 10))[:3], (0, 128, 0))) and "pdftoppm" in note


EPS = """%!PS-Adobe-3.0 EPSF-3.0
%%BoundingBox: 0 0 100 50
%%Title: Badge
%%Creator: hand
%%EndComments
1 0 0 setrgbcolor 0 0 100 50 rectfill
0 0 0 setrgbcolor /Helvetica findfont 12 scalefont setfont 10 20 moveto (Hello) show
%%EOF
"""


def test_eps_description_and_drawing(services, tmp_path):
    path = tmp_path / "badge.eps"
    path.write_text(EPS)
    info = vector.read_vector(path)
    assert info.kind == "EPS" and info.dsc["Title"] == "Badge" and info.page_sizes == [(100.0, 50.0)]
    assert "Hello" in info.text
    if vector.find_ghostscript():
        image, note = vector.render(path, 1, 400)
        assert "Ghostscript" in note and image.getpixel((5, 5))[:3] == (255, 0, 0)
    tiff = io.BytesIO()
    Image.new("RGB", (20, 10), (1, 2, 3)).save(tiff, "TIFF")
    postscript = EPS.encode()
    header = struct.pack("<4sIIIIIIH", b"\xc5\xd0\xd3\xc6", 30, len(postscript), 0, 0, 30 + len(postscript),
                         len(tiff.getvalue()), 0xFFFF)
    dos = tmp_path / "dos.eps"
    dos.write_bytes(header + postscript + tiff.getvalue())
    services.settings.graphics.ghostscript = "off"
    image, note = vector.render(dos, 1, 400, services.settings.graphics)
    assert image.size == (20, 10) and "TIFF preview" in note
    not_ps = tmp_path / "x.eps"
    not_ps.write_bytes(b"hello")
    with pytest.raises(GraphicsError):
        vector.read_vector(not_ps)


@pytest.mark.skipif(not animation.jxl_available(), reason="pillow-jxl-plugin not installed")
def test_jpeg_xl_convert_and_read(services, tmp_path):
    source = tmp_path / "photo.png"
    Image.new("RGB", (64, 32), (200, 10, 10)).save(source)
    result = convert(services, {"path": str(source), "format": "jxl"})
    assert result.ok and Path(result.files[0]).suffix == ".jxl"
    info = animation.read_multi(Path(result.files[0]))
    assert info.format == "JPEG XL" and (info.width, info.height) == (64, 32)
    back = convert(services, {"path": result.files[0], "format": "png"})
    assert back.ok and abs(Image.open(back.files[0]).convert("RGB").getpixel((5, 5))[0] - 200) < 12


# --------------------------------------------------------------------------- #
# Wiring
# --------------------------------------------------------------------------- #

def test_inspect_file_covers_every_family(services, tmp_path):
    from engine.api.routes.files.files import describe_graphic_upload
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    gpl = tmp_path / "p.gpl"
    gpl.write_bytes(palettes.write_palette(palettes.palette_from_colours(["red", "blue"], "P"), "gpl"))
    ico = tmp_path / "i.ico"
    icons.write_icon(Image.new("RGBA", (64, 64), "red"), ico, "ico", [16, 32])
    gif = tmp_path / "a.gif"
    animation.write_animation(frames_rgb(3), gif, "gif", 100)
    ball = tmp_path / "ball.json"
    ball.write_text(json.dumps(LOTTIE))
    cases = {gpl: "GIMP palette p.gpl", ico: "Windows icon i.ico: 2 images", gif: "GIF a.gif: 40x30",
             ball: "Lottie JSON ball.json", make_ai(tmp_path): "PDF-based Illustrator file poster.ai"}
    if FONT is not None:
        font_copy = tmp_path / FONT.name
        shutil.copy(FONT, font_copy)
        cases[font_copy] = f"Font file {FONT.name}"
    context = make_context(services)
    for path, needle in cases.items():
        result = asyncio.run(InspectFileTool().run({"path": str(path)}, context))
        assert result.ok and needle in result.output, (path.name, result.output[:300])
        assert any(Path(f).name.endswith("_preview.png") for f in result.files), path.name
        info = services.files.save_bytes("upload-graphics", path.name, path.read_bytes())
        assert asyncio.run(describe_graphic_upload(services, info))["description"], path.name
    # a TIFF scan stays with the document reader of summarize_document (its text is read, not its structure)
    tiff = tmp_path / "scan.tif"
    animation.write_pages(frames_rgb(2), tiff)
    called = []

    async def fake_read(self, path, arguments, context):
        called.append(path)
        from engine.tools.framework.base import ToolResult
        return ToolResult("read")

    original = SummarizeDocumentTool._read
    SummarizeDocumentTool._read = fake_read
    try:
        asyncio.run(SummarizeDocumentTool().run({"path": str(tiff)}, context))
    finally:
        SummarizeDocumentTool._read = original
    assert called == [tiff]
    inspected = asyncio.run(InspectFileTool().run({"path": str(tiff)}, context))
    assert "TIFF scan.tif: 40x30" in inspected.output and "2 pages" in inspected.output
