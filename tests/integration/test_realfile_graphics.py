"""
T44: graphics files made by the real programs, read and converted by CarlEgid (engine/formats/graphics, convert_graphic).

Files kept in tests/fixtures/realfiles (made on 2026-11-22, so these checks run on any machine):
  gimp/*.xcf        GIMP 3.2.8 in batch mode (Script-Fu, the generator below): every composited blend mode, new and
                    legacy; a half-float linear image with a layer mask and a hidden layer; a group with an offset
                    child; *.gimp.png is GIMP's own export of each (gimp_export)
  krita/*.kra       Krita 5.2.11 (krita --export) from an OpenRaster CarlEgid wrote: the blend modes, and a noisy
                    layer Krita stores as a RAW tile; *.krita.png is Krita's own render
Checks: CarlEgid's composite equals GIMP's / Krita's render (GIMP's per-layer blend spaces: 2.10+ modes composite in
linear light, screen / overlay / difference blend in perceptual values, addition is not clipped, legacy modes stay
perceptual and the legacy overlay is GIMP's soft light); Krita's raw tiles are pixel-interleaved (they were decoded
as channel-planar); convert_graphic xcf -> png and kra -> ora.

Live checks, each skipped with the reason when its program is missing: a .kra CarlEgid writes, opened by Krita (it
was blank: raw tiles written channel-planar); the GIMP generator itself (slow: GIMP starts in about 20 s); an SVG from
LuaLaTeX + pdftocairo rasterized like pdftocairo's PNG; system fonts read like fc-scan; WOFF / WOFF2 from fontTools.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from engine.formats.graphics import formats

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "realfiles"
MODES = ["NORMAL", "MULTIPLY", "SCREEN", "OVERLAY", "DIFFERENCE", "ADDITION", "DARKEN-ONLY", "LIGHTEN-ONLY"]


def pixels(image) -> np.ndarray:
    return np.asarray(image.convert("RGBA")).astype(int)


def max_difference(first, second) -> int:
    return int(np.abs(pixels(first) - pixels(second)).max())


@pytest.fixture()
def visible_folder(tmp_path):
    """A work folder a snap program can reach (snaps see only non-hidden folders of the home, not /tmp)."""
    folder = Path(tempfile.mkdtemp(prefix="carlegid-test-", dir=Path.home()))
    try:
        yield folder
    finally:
        shutil.rmtree(folder, ignore_errors=True)


# --------------------------------------------------------------------------- #
# Files made by GIMP and Krita (fixtures)
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("name", ["blend_modes", "half_float_mask", "group_offsets"])
def test_xcf_made_by_gimp_composites_like_gimp(name):
    composite, note = formats.layered_composite(FIXTURES / "gimp" / f"{name}.xcf")
    assert "composited by CarlEgid" in note and "drawn as normal" not in note
    assert max_difference(composite, Image.open(FIXTURES / "gimp" / f"{name}.gimp.png")) <= 2


def test_xcf_description_names_what_gimp_shows():
    text = formats.describe(FIXTURES / "gimp" / "blend_modes.xcf")
    assert "17 layers" in text and "OVERLAY-LEGACY: paint, 8x16 at (88, 0), soft light (legacy), opacity 80%" in text
    assert "SCREEN: paint, 8x16 at (16, 0), screen, opacity 80%" in text
    text = formats.describe(FIXTURES / "gimp" / "half_float_mask.xcf")
    assert "precision 16-bit float, linear" in text and "overlay, opacity 80%, mask" in text and "hidden" in text
    text = formats.describe(FIXTURES / "gimp" / "group_offsets.xcf")
    assert "- Group: group" in text and "    - Child: paint, 32x24 at (30, 20)" in text and "Sfondo città" in text


def test_kra_made_by_krita_is_read_and_composited_like_krita():
    from engine.formats.graphics.layered import composite, flatten_groups, read_kra

    path = FIXTURES / "krita" / "blend_modes.kra"
    assert "Krita file blend_modes.kra: 64x16 pixels, 9 layers" in formats.describe(path)
    image = read_kra(path)
    reference = Image.open(FIXTURES / "krita" / "blend_modes.krita.png")
    assert max_difference(image.merged, reference) == 0
    flatten_groups(image.layers)
    assert max_difference(composite(image)[0], reference) <= 2


def test_a_raw_tile_written_by_krita_is_read_pixel_by_pixel():
    from engine.formats.graphics.layered import composite, flatten_groups, read_kra

    image = read_kra(FIXTURES / "krita" / "raw_tile.kra")       # the noise layer's tile is stored raw (flag 0)
    flatten_groups(image.layers)
    assert max_difference(composite(image)[0], image.merged) <= 1


def test_convert_graphic_turns_the_real_files_into_png_and_ora(services, tmp_path):
    from engine.formats.graphics.layered import read_ora
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.graphics import ConvertGraphicTool

    async def emit(event):
        return None

    context = ToolContext(conversation_id="realfile-graphics", model_name="m", services=services, emit=emit)
    tool = ConvertGraphicTool()
    xcf = FIXTURES / "gimp" / "blend_modes.xcf"
    result = asyncio.run(tool.run({"path": str(xcf), "format": "png", "engine": "builtin"}, context))
    assert result.ok, result.output
    assert max_difference(Image.open(result.files[0]), Image.open(FIXTURES / "gimp" / "blend_modes.gimp.png")) <= 2
    result = asyncio.run(tool.run({"path": str(FIXTURES / "krita" / "blend_modes.kra"), "format": "ora"}, context))
    assert result.ok, result.output
    ora = read_ora(result.files[0])
    assert len(ora.pixel_layers) == 9 and [layer.blend for layer in ora.layers][:3] == ["lighten", "darken", "addition"]
    assert max_difference(ora.merged, Image.open(FIXTURES / "krita" / "blend_modes.krita.png")) <= 2


# --------------------------------------------------------------------------- #
# xcf -> kra / ora: GIMP's modes the way Krita draws them (engine/formats/graphics/xcf_krita.py)
# --------------------------------------------------------------------------- #

# Krita 5.2.11's export of each converted fixture against GIMP 3.2.8's, in levels (the A/B of T44, 2026-12-01):
# before the change blend_modes 41 (its legacy overlay column 21 / 20), half_float_mask 3, group_offsets 61 / 60;
# after it the legacy overlay columns are 0, group_offsets.kra is 1 (a linear-light document). What stays is what
# Krita cannot draw in one document space: GIMP's per-layer spaces in a file that mixes legacy and 2.10+ modes, and
# every linear-light composite in OpenRaster (no colour space); the conversion names those layers.
KRITA_AGAINST_GIMP = {("blend_modes", "kra"): 41, ("blend_modes", "ora"): 41, ("half_float_mask", "kra"): 3,
                      ("half_float_mask", "ora"): 3, ("group_offsets", "kra"): 2, ("group_offsets", "ora"): 60}


def convert_for_krita(services, name: str, fmt: str):
    from engine.tools.framework.base import ToolContext
    from engine.tools.media.graphics import ConvertGraphicTool

    async def emit(event):
        return None

    context = ToolContext(conversation_id="realfile-graphics", model_name="m", services=services, emit=emit)
    result = asyncio.run(ConvertGraphicTool().run({"path": str(FIXTURES / "gimp" / f"{name}.xcf"), "format": fmt},
                                                  context))
    assert result.ok, result.output
    return result.files[0], result.output


def legacy_overlay_columns(image) -> np.ndarray:
    """The column of blend_modes.xcf's OVERLAY-LEGACY layer (the 12th of 16, 8 pixels wide, after NORMAL..ADDITION
    and NORMAL-LEGACY..SCREEN-LEGACY)."""
    return pixels(image)[:, 8 * 12:8 * 13]


def test_xcf_to_kra_and_ora_keep_gimps_modes_for_krita(services):
    from engine.formats.graphics.layered import composite_image, read_kra, read_ora
    from engine.formats.graphics.layered.model import LEGACY_SOFT_LIGHT

    for name in ("blend_modes", "half_float_mask", "group_offsets"):
        gimp = Image.open(FIXTURES / "gimp" / f"{name}.gimp.png")
        for fmt in ("kra", "ora"):
            path, output = convert_for_krita(services, name, fmt)
            image = (read_kra if fmt == "kra" else read_ora)(path)
            assert max_difference(image.merged, gimp) <= 2, (name, fmt)       # the file's merged image is GIMP's
            if name == "blend_modes":
                legacy = [layer for layer in image.layers if layer.name == "OVERLAY-LEGACY"][0]
                assert legacy.blend == LEGACY_SOFT_LIGHT
                assert "Krita draws 8 layer(s) differently from GIMP, up to 41 levels" in output
                assert "Base" not in output.split("differently from GIMP")[1].split("\n")[0]    # opaque: any space
            if (name, fmt) == ("group_offsets", "kra"):
                assert image.info["colour space"] == "RGBA16" and image.info["linear light"]
                assert "16-bit linear-light document" in output and "differently from GIMP" not in output
                image.merged = None
                assert max_difference(composite_image(image)[0], gimp) <= 2      # read back in linear light
    path, output = convert_for_krita(services, "blend_modes", "ora")
    assert "krita:soft_light_pegtop_delphi" in output and "other OpenRaster readers draw it as normal" in output


@pytest.mark.skipif(shutil.which("krita") is None, reason="Krita is not installed")
@pytest.mark.parametrize("name,fmt", sorted(KRITA_AGAINST_GIMP))
def test_krita_draws_the_converted_xcf_like_gimp(services, visible_folder, name, fmt):
    path, _ = convert_for_krita(services, name, fmt)
    source = visible_folder / path.name
    shutil.copy(path, source)
    rendered = visible_folder / "rendered.png"
    subprocess.run([shutil.which("krita"), "--nosplash", "--export", "--export-filename", str(rendered), str(source)],
                   capture_output=True, timeout=300)
    assert rendered.is_file(), "Krita did not export the file"
    gimp = Image.open(FIXTURES / "gimp" / f"{name}.gimp.png")
    assert max_difference(Image.open(rendered), gimp) <= KRITA_AGAINST_GIMP[(name, fmt)]
    if name == "blend_modes":
        difference = np.abs(legacy_overlay_columns(Image.open(rendered)) - legacy_overlay_columns(gimp))
        assert int(difference.max()) <= 1                                   # was 21: GIMP's soft light, not Krita's


# --------------------------------------------------------------------------- #
# Live: Krita and GIMP
# --------------------------------------------------------------------------- #

def _blend_layers():
    from engine.formats.graphics.layered import Layer

    base = Image.new("RGBA", (64, 16), (40, 120, 200, 255))
    base.paste((220, 60, 90, 255), (0, 8, 64, 16))
    modes = ["normal", "multiply", "screen", "overlay", "difference", "addition", "darken", "lighten"]
    tops = [Layer(mode, x=8 * n, opacity=0.8, blend=mode, image=Image.new("RGBA", (8, 16), (250, 200, 30, 255)))
            for n, mode in enumerate(modes)]
    return tops[::-1] + [Layer("Base", image=base)]


@pytest.mark.skipif(shutil.which("krita") is None, reason="Krita is not installed")
def test_krita_opens_the_kra_carlegid_writes(visible_folder):
    from engine.formats.graphics.layered import read_kra, write_kra

    source = write_kra(visible_folder / "carlegid.kra", _blend_layers(), 64, 16)
    rendered = visible_folder / "rendered.png"
    subprocess.run([shutil.which("krita"), "--nosplash", "--export", "--export-filename", str(rendered), str(source)],
                   capture_output=True, timeout=300)
    assert rendered.is_file(), "Krita did not export the file"
    assert max_difference(Image.open(rendered), read_kra(source).merged) <= 2      # it was fully transparent
    assert max_difference(Image.open(rendered), Image.open(FIXTURES / "krita" / "blend_modes.krita.png")) <= 2


def gimp_blend_script(target: Path) -> str:
    """The Script-Fu that made gimp/blend_modes.xcf: every composited mode, new then legacy, over two colours."""
    modes = MODES + [mode + "-LEGACY" for mode in MODES]
    layers = "".join(
        f'(let ((l (car (gimp-layer-new image "{mode}" 8 16 RGBA-IMAGE 80 LAYER-MODE-{mode}))))'
        f"(gimp-image-insert-layer image l 0 -1) (gimp-layer-set-offsets l {8 * n} 0)"
        "(gimp-context-set-foreground '(250 200 30)) (gimp-drawable-fill l FILL-FOREGROUND))"
        for n, mode in enumerate(modes))
    width = 8 * len(modes)
    return (f"(let* ((image (car (gimp-image-new {width} 16 RGB)))"
            f'(bg (car (gimp-layer-new image "Base" {width} 16 RGB-IMAGE 100 LAYER-MODE-NORMAL))))'
            "(gimp-image-insert-layer image bg 0 0)"
            "(gimp-context-set-foreground '(40 120 200)) (gimp-drawable-fill bg FILL-FOREGROUND)"
            f"(gimp-image-select-rectangle image CHANNEL-OP-REPLACE 0 8 {width} 8)"
            "(gimp-context-set-foreground '(220 60 90)) (gimp-drawable-edit-fill bg FILL-FOREGROUND)"
            f'(gimp-selection-none image) {layers} (gimp-file-save RUN-NONINTERACTIVE image "{target}" -1))')


@pytest.mark.slow
def test_gimp_made_blend_modes_composite_like_gimps_export(visible_folder):
    from types import SimpleNamespace

    from engine.formats.graphics.xcf import _gimp3, find_gimp, gimp_export

    program = find_gimp()
    if program is None or not _gimp3(program):
        pytest.skip("GIMP 3 is not installed")
    source = visible_folder / "modes.xcf"
    subprocess.run([program, "-i", "--no-data", "--no-fonts", "--quit", "--batch-interpreter=plug-in-script-fu-eval",
                    "-b", gimp_blend_script(source)], capture_output=True, timeout=300)
    assert source.is_file(), "GIMP did not write the XCF"
    exported = visible_folder / "out" / "modes.png"
    gimp_export(source, exported, SimpleNamespace(gimp="auto", gimp_allow_snap=True))
    assert max_difference(formats.layered_composite(source)[0], Image.open(exported)) <= 2


# --------------------------------------------------------------------------- #
# Live: SVG and fonts
# --------------------------------------------------------------------------- #

TEX = r"""\documentclass{article}
\usepackage[paperwidth=6cm,paperheight=3cm,margin=3mm]{geometry}\usepackage{xcolor}\pagestyle{empty}
\begin{document}\textbf{Città} di prova\par{\color{red}\rule{2cm}{5mm}}\ {\color{blue}\rule{1cm}{3mm}}\end{document}
"""


@pytest.mark.skipif(shutil.which("lualatex") is None or shutil.which("pdftocairo") is None,
                    reason="lualatex or pdftocairo (poppler-utils) is not installed")
def test_an_svg_made_by_pdftocairo_is_read_and_rasterized_like_pdftocairo(tmp_path):
    from engine.formats.graphics.svg.rasterize import rasterize

    (tmp_path / "doc.tex").write_text(TEX, encoding="utf-8")
    subprocess.run(["lualatex", "-interaction=batchmode", "doc.tex"], cwd=tmp_path, capture_output=True, timeout=300)
    if not (tmp_path / "doc.pdf").is_file():
        pytest.skip("lualatex could not typeset the page (fonts or packages missing)")
    subprocess.run(["pdftocairo", "-svg", "doc.pdf", "doc.svg"], cwd=tmp_path, check=True, timeout=120)
    subprocess.run(["pdftocairo", "-png", "-r", "96", "-singlefile", "doc.pdf", "ref"], cwd=tmp_path, check=True,
                   timeout=120)
    svg = tmp_path / "doc.svg"
    assert "width/height 170.079pt x 85.039pt" in formats.describe(svg)
    reference = Image.open(tmp_path / "ref.png")
    image, skipped = rasterize(svg.read_bytes(), *reference.size, "white")
    assert not skipped
    difference = np.abs(np.asarray(reference.convert("L")).astype(int) - np.asarray(image.convert("L")).astype(int))
    assert difference.mean() < 3 and (difference > 64).mean() < 0.02


def _fc_charset_size(charset: str) -> int:
    total = 0
    for part in charset.split():
        first, _, last = part.partition("-")
        total += int(last or first, 16) - int(first, 16) + 1
    return total


@pytest.mark.skipif(shutil.which("fc-list") is None or shutil.which("fc-scan") is None,
                    reason="fontconfig's fc-list / fc-scan are not installed")
def test_system_fonts_are_read_like_fc_scan():
    from engine.formats.graphics import fonts

    listed = subprocess.run(["fc-list", "--format", "%{file}\n"], capture_output=True, text=True, timeout=120).stdout
    files = sorted({line for line in listed.splitlines() if line.lower().endswith((".ttf", ".otf", ".ttc"))})
    if not files:
        pytest.skip("no TrueType / OpenType font installed")
    for file in files[::max(1, len(files) // 20)]:
        scanned = subprocess.run(["fc-scan", "--format", "%{index}\t%{family[0]}\t%{variable}\t%{charset}\n", file],
                                 capture_output=True, text=True, timeout=120).stdout.splitlines()
        faces = [row.split("\t") for row in scanned]
        faces = [face for face in faces if int(face[0]) < 65536 and face[2] != "True"]   # named / variable entries
        font = fonts.read_font(Path(file))
        assert len(font.fonts) == len(faces), file
        for info, (_index, family, _variable, charset) in zip(font.fonts, faces):
            assert family in {info.names.get("family"), info.names.get("typographic family")}, file
            # fontconfig leaves out the characters whose glyph is empty: never more than CarlEgid's cmap count
            assert _fc_charset_size(charset) <= len(info.characters), file
        assert fonts.sample_sheet(font).size[0] > 0


def _font_tools_python() -> str | None:
    for candidate in (os.environ.get("CARLEGID_AGENT_PYTHON"),
                      str(Path.home() / "miniforge3" / "envs" / "chatbot_agent" / "bin" / "python")):
        if candidate and Path(candidate).exists() and subprocess.run(
                [candidate, "-c", "import fontTools, brotli"], capture_output=True, timeout=120).returncode == 0:
            return candidate
    return None


def test_woff_and_woff2_made_by_font_tools_match_their_source(tmp_path):
    from engine.formats.graphics import fonts

    python = _font_tools_python()
    if python is None:
        pytest.skip("no Python with fontTools and brotli (the agent's env)")
    source = next((Path(line) for line in subprocess.run(
        ["fc-list", "--format", "%{file}\n"], capture_output=True, text=True, timeout=120).stdout.splitlines()
        if line.endswith(".ttf")), None) if shutil.which("fc-list") else None
    if source is None:
        pytest.skip("no TrueType font installed")
    made = subprocess.run([python, "-I", "-c", "import sys\nfrom fontTools.ttLib import TTFont\n"
                           "for flavor in ('woff', 'woff2'):\n"
                           "    font = TTFont(sys.argv[1]); font.flavor = flavor; font.save(sys.argv[2] + '.' + flavor)",
                           str(source), str(tmp_path / "web")], capture_output=True, text=True, timeout=300)
    assert made.returncode == 0, made.stderr
    original = fonts.read_font(source).fonts[0]
    for flavor in ("woff", "woff2"):
        font = fonts.read_font(tmp_path / f"web.{flavor}", python)
        assert font.kind == flavor and font.fonts[0].characters == original.characters
        assert font.fonts[0].glyphs == original.glyphs and font.fonts[0].names == original.names
