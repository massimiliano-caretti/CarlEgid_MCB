"""
Graphics readers and painters against hostile files (code review): every case here crashed, hung or exhausted the
memory before its fix.

  - SVG: negative / infinite sizes, <use> cycles (RecursionError) and "use bombs" (exponential drawing), infinite
    coordinates in the painter, path data with many sub-paths (quadratic point counting);
  - layered files: the pixel budget of all the layers of one file (ORA, XCF), LZF copies;
  - fonts: overlapping cmap groups, WOFF tables that together unpack beyond the limit;
  - palettes: a "Columns:" line far larger than the palette; Lottie: precomposition bombs, JSON nested too deeply;
  - animations: the preview decodes only the frames its contact sheet shows.
"""

from __future__ import annotations

import json
import struct
import time
import zlib

import pytest
from PIL import Image

import engine.formats.graphics as graphics
from engine.formats.graphics import GraphicsError, animation, fonts, layered, lottie, palettes, raster, svg
from engine.formats.graphics.layered import Layer


@pytest.fixture
def small_limits(monkeypatch):
    """1 MP per image: the layer pixel budget becomes LAYER_PIXEL_BUDGET MP."""
    monkeypatch.setattr(graphics, "_LIMITS", graphics.Limits(max_megapixels=1))


# --------------------------------------------------------------------------- #
# SVG
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("attributes, expected", [
    ('width="-100" height="-50" viewBox="0 0 40 20"', (40.0, 20.0)),
    ('width="0" height="0"', svg.DEFAULT_SIZE),
    ('width="1e400" height="10"', (300.0, 10.0)),
    ('viewBox="0 0 inf 10"', svg.DEFAULT_SIZE),
])
def test_svg_size_ignores_non_positive_and_infinite_lengths(attributes, expected):
    root = svg.parse_svg(f'<svg xmlns="http://www.w3.org/2000/svg" {attributes}/>')
    assert svg.natural_size(root) == expected
    width, height = svg.output_size(root, 4000)
    assert width >= 1 and height >= 1


def test_svg_use_cycle_does_not_recurse_forever():
    text = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="20" height="20">'
            '<use id="a" xlink:href="#b"/><use id="b" xlink:href="#a"/><rect width="5" height="5"/></svg>')
    image, _skipped = svg.rasterize(text, 20, 20)
    assert image.size == (20, 20)


def test_svg_use_bomb_is_cut_at_the_drawing_budget():
    groups = ['<g id="g0"><g/></g>'] + [
        f'<g id="g{level}">' + f'<use xlink:href="#g{level - 1}"/>' * 10 + "</g>" for level in range(1, 8)]
    text = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="10" '
            'height="10"><defs>' + "".join(groups) + '</defs><use xlink:href="#g7"/></svg>')    # 10^7 draws
    started = time.monotonic()
    _image, skipped = svg.rasterize(text, 10, 10)
    assert time.monotonic() - started < 30
    assert any("beyond the first" in item for item in skipped)


def test_svg_infinite_coordinates_are_not_drawn_and_do_not_crash():
    text = ('<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
            '<path d="M0 0 L1e400 5 L5 5 Z" stroke="red" stroke-width="1e400"/>'
            '<g transform="scale(1e308) scale(1e308)"><rect width="5" height="5"/><text x="1" y="1">x</text></g>'
            '<path d="M0 0 C1e400 0 1 1 2 2"/></svg>')
    image, _skipped = svg.rasterize(text, 20, 20)
    assert image.size == (20, 20)


def test_path_with_many_subpaths_is_parsed_in_linear_time():
    data = "M0 0 " * 150_000
    started = time.monotonic()
    paths = raster.parse_path(data)
    assert len(paths) == 150_000 and time.monotonic() - started < 10
    with pytest.raises(ValueError, match="too complex"):
        raster.parse_path("M0 0 L1 1 " * 300, max_points=500)


# --------------------------------------------------------------------------- #
# Layered files
# --------------------------------------------------------------------------- #

def test_ora_layers_share_one_pixel_budget(tmp_path, small_limits, monkeypatch):
    path = tmp_path / "many.ora"
    monkeypatch.setattr(graphics, "_LIMITS", graphics.Limits())               # written with the normal limits
    big = [Layer(f"L{i}", image=Image.new("RGBA", (1000, 900), (i, 0, 0, 255))) for i in range(5)]
    layered.write_ora(path, big)
    monkeypatch.setattr(graphics, "_LIMITS", graphics.Limits(max_megapixels=1))
    image = layered.read_ora(path)
    decoded = [layer for layer in image.layers if layer.image is not None]
    assert len(image.layers) == 5 and len(decoded) == layered.LAYER_PIXEL_BUDGET
    assert any("pixel limit" in note for note in image.notes)


def test_pixel_budget_counts_down_and_refuses():
    budget = layered.PixelBudget(100)
    budget.take(5, 10, "a")
    budget.take(10, 5, "b")
    with pytest.raises(layered.PixelBudgetExceeded):
        budget.take(1, 1, "c")


def test_xcf_layers_beyond_the_budget_stay_listed(tmp_path, small_limits):
    from engine.formats.graphics import xcf

    from tests.unit.formats.graphics.test_graphics_layered import XcfBuilder, rgba

    builder = XcfBuilder(1000, 900, 11, 2, precision=150)
    for number in range(5):
        builder.add(f"Layer {number}", rgba(1000, 900, (number, 0, 0, 255)))
    path = tmp_path / "many.xcf"
    path.write_bytes(builder.build())
    image = xcf.read_xcf(path)
    assert [layer.name for layer in image.layers] == [f"Layer {n}" for n in range(5)]
    assert sum(layer.image is not None for layer in image.layers) == layered.LAYER_PIXEL_BUDGET
    assert any("pixel limit" in note for note in image.notes)


def test_lzf_back_reference_without_overlap():
    stream = bytes([3]) + b"abcd" + bytes([2 << 5, 3])          # literal "abcd", then copy 4 bytes from distance 4
    assert layered.lzf_decompress(stream, 8) == b"abcdabcd"


# --------------------------------------------------------------------------- #
# Fonts
# --------------------------------------------------------------------------- #

def test_cmap_with_overlapping_full_range_groups_ends_quickly():
    groups = 50_000
    subtable = struct.pack(">HHIII", 12, 0, 16 + 12 * groups, 0, groups) + struct.pack(">III", 0, 0x10FFFF, 1) * groups
    data = struct.pack(">HH", 0, 1) + struct.pack(">HHI", 3, 10, 12) + subtable
    started = time.monotonic()
    codes = fonts._cmap(data, 0, len(data))
    assert time.monotonic() - started < 10 and len(codes) == 0x110000


def test_woff_tables_unpacking_beyond_the_limit_together_are_refused(monkeypatch):
    monkeypatch.setattr(fonts, "MAX_SFNT_BYTES", 1000)
    raw = b"x" * 600
    packed = zlib.compress(raw)
    count = 2
    body_offset = 44 + 20 * count
    directory = b"".join(struct.pack(">4sIIII", tag, body_offset, len(packed), len(raw), 0) for tag in (b"aaaa", b"bbbb"))
    header = struct.pack(">4sIIHHI", b"wOFF", 0x00010000, 0, count, 0, 0).ljust(44, b"\x00")
    with pytest.raises(GraphicsError, match="too large"):
        fonts.woff_to_sfnt(header + directory + packed)


def test_woff_to_sfnt_directory_offsets_follow_the_padded_tables():
    tables = [(b"aaaa", b"12345"), (b"bbbb", b"678")]
    body_offset = 44 + 20 * len(tables)
    directory, body = b"", b""
    for tag, raw in tables:
        directory += struct.pack(">4sIIII", tag, body_offset + len(body), len(raw), len(raw), 0)
        body += raw + b"\x00" * ((4 - len(raw) % 4) % 4)
    header = struct.pack(">4sIIHHI", b"wOFF", 0x00010000, 0, len(tables), 0, 0).ljust(44, b"\x00")
    sfnt = fonts.woff_to_sfnt(header + directory + body)
    for number, (_tag, raw) in enumerate(tables):
        _tag2, _checksum, start, length = struct.unpack_from(">4sIII", sfnt, 12 + 16 * number)
        assert sfnt[start:start + length] == raw and start % 4 == 0


# --------------------------------------------------------------------------- #
# Palettes, Lottie, animations
# --------------------------------------------------------------------------- #

def test_swatch_image_ignores_an_absurd_column_count():
    palette = palettes.read_gpl(b"GIMP Palette\nColumns: 99999999999\n255 0 0 red\n0 255 0 green\n")
    image = palettes.swatch_image(palette, cell=10)
    assert image.size == (20, 26)


def test_lottie_precomposition_bomb_is_cut(tmp_path):
    assets = [{"id": "p0", "layers": [{"ty": 4, "ip": 0, "op": 10, "shapes": []}]}]
    for level in range(1, 8):
        assets.append({"id": f"p{level}", "layers": [{"ty": 0, "refId": f"p{level - 1}", "ip": 0, "op": 10}] * 10})
    data = {"v": "5.7", "fr": 30, "ip": 0, "op": 10, "w": 20, "h": 20, "assets": assets,
            "layers": [{"ty": 0, "refId": "p7", "ip": 0, "op": 10}]}
    path = tmp_path / "bomb.json"
    path.write_text(json.dumps(data))
    started = time.monotonic()
    image = lottie.render_frame(lottie.read_lottie(path), 1, 20)
    assert image.size == (20, 20) and time.monotonic() - started < 30


def test_lottie_nested_too_deeply_is_a_graphics_error(tmp_path):
    path = tmp_path / "deep.json"
    path.write_text('{"fr": 30, "layers": [], "x": ' + "[" * 200_000 + "]" * 200_000 + "}")
    with pytest.raises(GraphicsError):
        lottie.read_lottie(path)


def test_animation_frames_at_decodes_only_the_requested_frames(tmp_path):
    path = tmp_path / "anim.gif"
    pictures = [Image.new("RGB", (8, 8), (i * 4, 0, 0)) for i in range(50)]
    pictures[0].save(path, save_all=True, append_images=pictures[1:], duration=40, loop=0)
    shown = animation.sheet_indices(50)
    assert len(shown) == animation.MAX_SHEET_FRAMES and shown[0] == 0
    images = animation.frames_at(path, shown)
    assert len(images) == len(shown)
    assert len(animation.frames(path, 0, 3)) == 3
    with pytest.raises(GraphicsError, match="no frame"):
        animation.frames(path, 60, 1)
