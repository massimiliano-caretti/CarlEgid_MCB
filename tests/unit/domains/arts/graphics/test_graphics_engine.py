"""
engine/domains/arts/graphics (the "graphics" agent's computations), with expected values computed independently:

  - colour: CIEDE2000 against Sharma, Wu & Dalal's published test pairs, WCAG ratios (black / white 21:1, #767676 on
    white 4.54:1), Lab of pure red, naive CMYK, harmonies, tints / shades lightness order, Machado simulation and the
    red / green confusion;
  - sizes: formats, print pixels with bleed, effective ppi, viewing-distance ppi, sign letter height;
  - layout, icon sets, print-ready geometry and PDF boxes (pypdf), CMYK conversion, PDF/X (Ghostscript when
    installed), separations; cut paths (SVG units, outlines with holes and offsets, DXF / HPGL); SVG optimisation,
    recolouring, CSS animation; mockup homography; QR checks; motion presets and Lottie; brand kit PDF; checks.
"""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from engine.domains.arts.graphics import DesignError, brandkit, checks, colour, cutpaths, iconsets, layout, mockup, motion, printing
from engine.domains.arts.graphics import qr, sizes, vectors

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="100mm" height="50mm" viewBox="0 0 200 100">'
       '<g transform="translate(10,10)"><rect x="0" y="0" width="100" height="50" fill="#C8102E"/></g>'
       '<circle cx="150" cy="50" r="20" fill="#003DA5"/></svg>')


def _art(width=120, height=60, rgb=(200, 16, 46)):
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((10, 10, width - 11, height - 11), fill=rgb + (255,))
    return image


# --------------------------------------------------------------------------- #
# Colour
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("first, second, expected", [
    ((50.0, 2.6772, -79.7751), (50.0, 0.0, -82.7485), 2.0425),
    ((50.0, 3.1571, -77.2803), (50.0, 0.0, -82.7485), 2.8615),
    ((50.0, 2.5, 0.0), (73.0, 25.0, -18.0), 27.1492),
    ((50.0, 2.5, 0.0), (50.0, 0.0, -2.5), 4.3065),
    ((60.2574, -34.0099, 36.2677), (60.4626, -34.1751, 39.4387), 1.2644),
    ((2.0776, 0.0795, -1.1350), (0.9033, -0.0636, -0.5514), 0.9082),
])
def test_ciede2000_matches_the_published_test_data(first, second, expected):
    assert colour.delta_e_lab(first, second) == pytest.approx(expected, abs=1e-4)


def test_wcag_contrast_and_values():
    assert colour.contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0)
    grey = colour.contrast_ratio(colour.parse("#767676"), (255, 255, 255))
    assert grey == pytest.approx(4.54, abs=0.01) and colour.wcag(grey)["AA"] and not colour.wcag(grey)["AAA"]
    assert not colour.wcag(4.4999)["AA"] and colour.wcag(4.4999)["AA large"]
    red = colour.describe((255, 0, 0))
    assert red["hex"] == "#FF0000" and red["lab_d65"] == [53.24, 80.09, 67.2]
    assert red["cmyk_naive_percent"] == [0.0, 100.0, 100.0, 0.0] and red["contrast_on_white"] == 4.0
    assert colour.naive_cmyk((0, 0, 0)) == (0.0, 0.0, 0.0, 100.0)
    assert [colour.hex_of(c) for c in colour.harmony((255, 0, 0), "triadic")] == ["#FF0000", "#00FF00", "#0000FF"]
    pairs = colour.contrast_matrix([(0, 0, 0), (255, 255, 255), (118, 118, 118)])
    assert pairs[0]["ratio"] == 21.0 and len(pairs) == 3


def test_tints_shades_are_ordered_by_lightness():
    base = (0, 100, 200)
    result = colour.tints_and_shades(base, 3)
    lightness = [colour.oklab(c)[0] for c in result["shades"][::-1] + [base] + result["tints"]]
    assert lightness == sorted(lightness)
    steps = [b - a for a, b in zip(lightness[3:], lightness[4:])]                # even OKLab steps towards white
    assert max(steps) - min(steps) < 0.01


def test_colour_vision_simulation():
    assert colour.simulate((128, 128, 128), "protanopia") == (128, 128, 128)          # greys stay grey
    grey = colour.simulate((255, 0, 0), "achromatopsia")
    assert grey[0] == grey[1] == grey[2] == colour.from_linear(0.2126)
    found = colour.confusions([(255, 0, 0), (0, 128, 0)])
    assert any(item["deficiency"] == "protanopia" for item in found)
    assert colour.confusions([(0, 0, 0), (255, 255, 255)]) == []
    image = colour.simulate_image(Image.new("RGBA", (2, 2), (255, 0, 0, 255)), "protanopia")
    assert image.getpixel((0, 0))[:3] == colour.simulate((255, 0, 0), "protanopia")
    with pytest.raises(DesignError):
        colour.simulate((0, 0, 0), "nope")


# --------------------------------------------------------------------------- #
# Sizes
# --------------------------------------------------------------------------- #

def test_sizes_and_resolution():
    story = sizes.lookup("Instagram Story")
    assert (story["width_px"], story["height_px"], story["ratio"]) == (1080, 1920, "9:16")
    assert sizes.lookup("a4")["width_mm"] == 210
    assert any(item["name"] == "youtube_thumbnail" for item in sizes.search("youtube thumbnail"))
    with pytest.raises(DesignError):
        sizes.lookup("nope")
    a4 = sizes.print_pixels(210, 297, 300, 3)
    assert a4["trim_px"] == [2481, 3508] and a4["with_bleed_px"] == [2552, 3579]   # ceil(216 / 25.4 * 300 = 2551.2)
    effective = sizes.effective_ppi(2480, 3508, 210, 297)
    assert effective["ppi"] == 300.0 and effective["ppi_across"] == 300.0   # 2480 / (210 / 25.4) = 299.96
    assert sizes.ppi_for_distance(1.0) == pytest.approx(87.3, abs=0.1)
    assert sizes.ppi_for_distance(0.3) == pytest.approx(291.0, abs=0.2)
    sign = sizes.letter_height(30, 30)                       # 30 m = 98.4 ft -> 3.28 in -> 83.3 mm
    assert sign["letter_height_mm"] == pytest.approx(83.3, abs=0.1)
    assert sizes.reading_distance(sign["letter_height_mm"]) == pytest.approx(30, abs=0.05)


# --------------------------------------------------------------------------- #
# Layout and icons
# --------------------------------------------------------------------------- #

def test_fit_modes_and_ecommerce():
    art = Image.new("RGBA", (400, 200), (255, 0, 0, 255))
    covered = layout.fit(art, 100, 100, "cover")
    assert covered.size == (100, 100) and covered.getpixel((0, 0))[3] == 255
    contained = layout.fit(art, 100, 100, "contain")
    assert contained.getpixel((50, 10))[3] == 0 and contained.getpixel((50, 50))[3] == 255
    padded = layout.fit(art, 100, 100, "pad", background=(255, 255, 255), margin_percent=10)
    assert padded.getpixel((5, 50)) == (255, 255, 255, 255) and padded.getpixel((50, 50))[:3] == (255, 0, 0)
    product = Image.new("RGB", (300, 200), (240, 240, 240))
    ImageDraw.Draw(product).rectangle((100, 50, 199, 149), fill=(0, 0, 200))
    result, info = layout.ecommerce(product, 1000, 80)
    assert result.size == (1000, 1000) and result.getpixel((5, 5)) == (255, 255, 255)
    assert info["product_px"] == [800, 800] and info["product_share_percent"] == 80.0
    with pytest.raises(DesignError):
        layout.ecommerce(Image.new("RGB", (50, 50), (9, 9, 9)))


def test_template_rows_escape_values():
    rows = layout.template_rows("title,price\nPane & Co <b>,3 €\n")
    text, missing = layout.fill_template('<text>{{ title }} {{price}} {{other}}</text>', rows[0])
    assert text == "<text>Pane &amp; Co &lt;b&gt; 3 € {{other}}</text>" and missing == ["other"]
    assert layout.placeholders("{{a}} {{ b }} {{a}}") == ["a", "b"]


@pytest.mark.parametrize("kind, expected", [
    ("favicon", {"favicon.ico", "apple-touch-icon.png", "site.webmanifest", "android-chrome-512x512.png"}),
    ("android", {"res/mipmap-xxxhdpi/ic_launcher.png", "playstore-icon.png"}),
    ("ios", {"AppIcon.appiconset/icon-1024.png", "AppIcon.appiconset/Contents.json"}),
    ("windows", {"app.ico"}),
])
def test_icon_sets(tmp_path, kind, expected):
    result = iconsets.write_set(_art(512, 512), kind, tmp_path / kind)
    assert expected <= set(result["files"])
    if kind == "android":
        with Image.open(tmp_path / kind / "res/mipmap-xxxhdpi/ic_launcher.png") as icon:
            assert icon.size == (192, 192)
    if kind == "ios":
        contents = json.loads((tmp_path / kind / "AppIcon.appiconset/Contents.json").read_text())
        assert {"filename": "icon-1024.png", "idiom": "universal", "platform": "ios",
                "size": "1024x1024"} in contents["images"]
        with Image.open(tmp_path / kind / "AppIcon.appiconset/icon-1024.png") as icon:
            assert icon.mode == "RGB"                                  # iOS icons are opaque
        assert any("cannot be transparent" in note for note in result["notes"])
    with pytest.raises(FileExistsError):
        iconsets.write_set(_art(), kind, tmp_path / kind)            # never into an existing folder


# --------------------------------------------------------------------------- #
# Print
# --------------------------------------------------------------------------- #

def test_print_geometry_boxes_and_naive_cmyk(tmp_path):
    from pypdf import PdfReader

    page, geometry = printing.compose(_art(400, 300), (85, 55), 3, 300, "mirror", True)
    assert geometry["trim_px"] == [1004, 650] and geometry["bleed_px"] == 36
    assert page.size == tuple(geometry["page_px"])
    corner = page.getpixel((geometry["slug_px"] // 2, geometry["slug_px"] // 2))
    assert corner == (255, 255, 255, 255)                        # the slug stays blank except for the marks
    cmyk, note = printing.to_cmyk(page, None)
    assert cmyk.mode == "CMYK" and "NOT colour-managed" in note
    pdf = printing.write_pdf(cmyk, tmp_path / "card.pdf", geometry)
    box = PdfReader(str(pdf)).pages[0]
    trim = [float(v) * 25.4 / 72 for v in box.trimbox]
    bleed = [float(v) * 25.4 / 72 for v in box.bleedbox]
    assert trim[2] - trim[0] == pytest.approx(85, abs=0.01) and trim[3] - trim[1] == pytest.approx(55, abs=0.01)
    assert trim[0] - bleed[0] == pytest.approx(3, abs=0.01)
    report = checks.pdf_preflight(pdf, 3)
    assert report["page_boxes"][0]["bleed_each_side_mm"] == [3.0, 3.0, 3.0, 3.0]
    assert any("not a PDF/X" in issue for issue in report["issues"])
    with pytest.raises(DesignError):
        printing.compose(_art(), (10, 10), 3, 300, "sideways")


def test_icc_conversion_and_pdfx_when_available(tmp_path):
    profile = printing.find_cmyk_profile("linux")
    if profile is None:
        pytest.skip("no CMYK ICC profile on this computer")
    page, geometry = printing.compose(_art(), (50, 50), 3, 150, "cover", False)
    cmyk, note = printing.to_cmyk(page, profile)
    assert cmyk.mode == "CMYK" and "converted from sRGB" in note
    gs = shutil.which("gs")
    if gs is None:
        pytest.skip("Ghostscript not installed")
    source = printing.write_pdf(cmyk, tmp_path / "in.pdf", geometry)
    target = tmp_path / "x.pdf"
    printing.pdfx(source, target, profile, gs, geometry, "Test")
    report = checks.pdf_preflight(target, 3)
    assert report["pdfx_version"] == "PDF/X-3:2002" and report["output_intents"]
    assert report["page_boxes"][0]["bleed_each_side_mm"] == [3.0, 3.0, 3.0, 3.0]


def test_pdfx_definition_fills_the_template():
    template = ("/Title (Title)\n/ICCProfile (ISO Coated sb.icc) def\n/OutputConditionIdentifier (CGATS TR001)\n"
                "/Info (none)\n")
    text = printing.pdfx_definition(template, Path("/tmp/a (b).icc"), "Card")
    assert "/ICCProfile (/tmp/a \\(b\\).icc) def" in text and "/Title (Card)" in text


def test_separations_assign_every_pixel():
    image = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    ImageDraw.Draw(image).rectangle((0, 0, 4, 9), fill=(250, 10, 10, 255))
    ImageDraw.Draw(image).rectangle((5, 0, 9, 4), fill=(10, 10, 240, 255))
    films, report = printing.separations(image, ["#FF0000", "#0000FF"])
    assert [ink for ink, _film in films] == ["#FF0000", "#0000FF"]
    assert [item["coverage_percent_of_design"] for item in report["inks"]] == [pytest.approx(66.67, abs=0.01),
                                                                              pytest.approx(33.33, abs=0.01)]
    red_film = films[0][1]
    assert red_film.getpixel((0, 0)) == 0 and red_film.getpixel((9, 0)) == 255 and red_film.getpixel((9, 9)) == 255


# --------------------------------------------------------------------------- #
# Cut paths
# --------------------------------------------------------------------------- #

def test_svg_polylines_in_millimetres():
    polylines, info = cutpaths.svg_polylines(SVG)
    assert info["bbox_mm"][:3] == [5.0, 5.0, 85.0] and info["bbox_mm"][3] == pytest.approx(35.0, abs=0.01)
    rect = polylines[0][0]
    assert {round(x, 3) for x, _y in rect} == {5.0, 55.0}            # 100 user units = 50 mm (100mm / 200 units)
    scaled, info = cutpaths.svg_polylines(SVG, width_mm=40)
    assert info["size_mm"][0] == pytest.approx(40.0)
    with pytest.raises(DesignError):
        cutpaths.svg_polylines('<svg xmlns="http://www.w3.org/2000/svg"><text>x</text></svg>')


def test_outline_holes_offset_and_writers():
    image = Image.new("RGBA", (200, 100), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 119, 69), fill=(255, 0, 0, 255))
    draw.rectangle((50, 30, 60, 40), fill=(0, 0, 0, 0))
    polylines, info = cutpaths.outline(image, 200, 0, 0.1)
    assert info["contours"] == 1 and info["size_mm"] == [100.0, 50.0]
    _all, info_holes = cutpaths.outline(image, 200, 0, 0.1, outer_only=False)
    assert info_holes["contours"] == 2
    grown, info_offset = cutpaths.outline(image, 200, 5, 0.2)
    assert info_offset["size_mm"] == [110.0, 60.0]
    hpgl = cutpaths.to_hpgl(polylines)
    assert hpgl.startswith("IN;\nSP1;\nPU") and hpgl.rstrip().endswith("SP0;")
    dxf = cutpaths.to_dxf(polylines)
    assert "AC1009" in dxf and dxf.count("VERTEX") == len(polylines[0][0]) and dxf.rstrip().endswith("EOF")
    svg = cutpaths.to_svg(polylines)
    assert 'width="100.000mm"' in svg and 'height="50.000mm"' in svg
    assert cutpaths.cut_length([([(0, 0), (3, 4)], False)]) == 5.0


def test_simplify_keeps_corners():
    square = [(0, 0)] + [(x, 0) for x in range(1, 10)] + [(10, 0), (10, 10), (0, 10)]
    assert cutpaths.simplify(square, 0.1) == [(0, 0), (10, 0), (10, 10), (0, 10)]


# --------------------------------------------------------------------------- #
# Vectors, motion, mockup, QR
# --------------------------------------------------------------------------- #

def test_optimise_and_recolour_svg():
    source = ('<svg xmlns="http://www.w3.org/2000/svg" xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape" '
              'width="100" height="100" viewBox="0 0 100 100"><metadata>x</metadata><g inkscape:label="L">'
              '<rect x="10.123456" y="10.000001" width="50" height="50" fill="#ff0000" style="stroke:#00ff00"/></g>'
              '<g></g><style>.a{fill:blue}</style><script>alert(1)</script></svg>')
    text, removed = vectors.optimise_builtin(source, 2)
    assert 'x="10.12"' in text and 'y="10"' in text and "inkscape" not in text and "<script" not in text
    assert removed["empty_groups"] == 1 and removed["elements"] >= 1
    assert vectors.difference(source, text) < 1.0
    mono, counts = vectors.recolour(source, "mono", "#123456")
    assert mono.count("#123456") >= 3 and sum(counts.values()) == 3
    mapped, counts = vectors.recolour(source, "map", mapping={"#fe0000": "#0000ff"})
    assert counts == {"#FF0000 -> #0000FF": 1}
    grey, _ = vectors.recolour(source, "greyscale")
    assert 'fill="#7F7F7F"' in grey


def test_css_animation_and_lottie(tmp_path):
    from engine.formats.graphics import lottie

    animated = motion.css_svg('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect width="5" '
                              'height="5"/></svg>', "pop", 1.5)
    assert "@keyframes carlegid-pop" in animated and 'class="carlegid-motion"' in animated
    assert "prefers-reduced-motion" in animated and "<script" not in animated
    drawn = motion.css_svg('<svg xmlns="http://www.w3.org/2000/svg"><path d="M0 0L5 5"/></svg>', "draw")
    assert 'pathLength="1"' in drawn
    data = motion.lottie_json(_art(), "pop", (200, 200), 1, 10)
    assert data["op"] == 10 and data["layers"][0]["ty"] == 2 and data["layers"][0]["ks"]["s"]["a"] == 1
    target = tmp_path / "logo.json"
    target.write_text(motion.lottie_text(data))
    movie = lottie.read_lottie(target)
    assert "image 1" in lottie.describe(target, movie)
    with pytest.raises(DesignError):
        motion.lottie_json(_art(), "wipe", (100, 100), 1, 10)


def test_motion_presets_end_on_the_artwork():
    art = _art(100, 50)
    for preset in motion.IMAGE_PRESETS:
        frames = motion.image_frames(art, preset, (200, 200), 1, 10)
        assert len(frames) == 10
        assert frames[-1].getbbox() == motion.image_frames(art, "fade_in", (200, 200), 1, 10)[-1].getbbox(), preset
    assert motion.state("fade_in", 0)["opacity"] == 0 and motion.state("pop", 1)["scale"] == pytest.approx(1)
    assert motion.ease_out_bounce(1.0) == pytest.approx(1.0) and motion.ease_out_back(1.0) == pytest.approx(1.0)
    text = motion.text_frames("Ciao mondo", "words", (320, 180), 1, 10, background=(255, 255, 255))
    assert len(text) == 10 and text[-1].convert("L").getextrema()[0] < 50
    with pytest.raises(DesignError):
        motion.timeline(100, 60)                                   # 6000 frames: beyond the cap


def test_mockup_homography_maps_the_corners():
    corners = [(100, 100), (300, 80), (310, 200), (90, 220)]
    coefficients = mockup.perspective_coefficients(corners, [(0, 0), (100, 0), (100, 50), (0, 50)])
    a, b, c, d, e, f, g, h = coefficients
    for (x, y), (u, v) in zip(corners, [(0, 0), (100, 0), (100, 50), (0, 50)]):
        w = g * x + h * y + 1
        assert (a * x + b * y + c) / w == pytest.approx(u, abs=1e-6)
        assert (d * x + e * y + f) / w == pytest.approx(v, abs=1e-6)
    photo = Image.new("RGB", (400, 300), (128, 128, 128))
    result, info = mockup.place(photo, Image.new("RGBA", (100, 50), (255, 0, 0, 255)), corners)
    assert result.getpixel((200, 150)) == (128, 0, 0)                 # multiply: red x mid grey
    assert result.getpixel((10, 10)) == (128, 128, 128) and 15 < info["photo_area_covered_percent"] < 30
    with pytest.raises(DesignError):
        mockup.perspective_coefficients([(0, 0), (1, 1), (2, 2), (3, 3)], [(0, 0), (1, 0), (1, 1), (0, 1)])


def test_qr_checks():
    code = qr.make("https://example.org", "H")
    good = qr.check(code, "#1A237E", "#FFFFFF", 4, 0.10, 30)
    assert good["issues"] == [] and good["modules"] == 29 and good["module_mm"] == pytest.approx(30 / 37, abs=1e-3)
    bad = qr.check(code, "#DDDDDD", "#222222", 2, 0.30, 10)
    text = " ".join(bad["issues"])
    assert bad["inverted"] and "quiet zone 2" in text and "logo covers 30.0%" in text and "finder" in text
    assert "0.27 mm" in text or "too small" in text
    # the pad is rounded out to whole modules: 14.5% asked on 29 modules hides 13 x 13 = 20.1% (> 15% for level H)
    near = qr.check(code, "#000000", "#FFFFFF", 4, 0.145)
    assert near["logo_covered_modules_percent"] == pytest.approx(100 * 169 / 841, abs=0.01)
    assert any("logo covers 14.5%" in issue for issue in near["issues"])
    low =qr.check(qr.make("x", "L"), "#777777", "#888888", 4)
    assert any("contrast" in issue for issue in low["issues"])
    image, svg = qr.render(code, "#000000", "#FFFFFF", 4, 10)
    assert image.size == (370, 370) and svg.startswith("<svg")
    with pytest.raises(DesignError):
        qr.make("x", "Z")


# --------------------------------------------------------------------------- #
# Checks and brand kit
# --------------------------------------------------------------------------- #

def test_raster_preflight(tmp_path):
    path = tmp_path / "flyer.png"
    Image.new("RGB", (1240, 1748), (255, 255, 255)).save(path, dpi=(150, 150))
    report = checks.raster_preflight(path, 148, 210, 0)
    assert report["pixels"] == [1240, 1748] and report["stored_ppi"] == [150.0, 150.0]
    assert report["print"]["ppi"] == pytest.approx(211.4, abs=0.1)
    assert any("resolution too low" in issue for issue in report["issues"])
    assert any("CMYK" in issue for issue in report["issues"])
    far = checks.raster_preflight(path, 148, 210, 0, viewing_distance_m=2)
    assert far["print"]["ppi_wanted"] == pytest.approx(43.7, abs=0.1) and not any(
        "resolution" in issue for issue in far["issues"])


def test_svg_preflight_and_brand_check(tmp_path):
    path = tmp_path / "logo.svg"
    path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><rect fill="#C8102E" width="5" '
                    'height="5"/><text style="fill:#00FF00;font-family:Comic Sans MS">A</text>'
                    '<circle r="1" fill="#ffffff"/></svg>', encoding="utf-8")
    report = checks.svg_preflight(path)
    assert report["colours"] == {"#C8102E": 1, "#00FF00": 1, "#FFFFFF": 1}
    assert any("text elements" in issue for issue in report["issues"])
    brand = checks.brand_check(report["colours"], ["#C8102E", "#003DA5"], 3.0, ["Comic Sans MS"], ["Inter"])
    assert brand["off_brand_colours"] == ["#00FF00"] and brand["off_brand_fonts"] == ["Comic Sans MS"]
    assert not brand["consistent"]
    assert next(c for c in brand["colours"] if c["colour"] == "#FFFFFF")["ok"]          # neutral
    near = checks.brand_check({"#C9112F": 0.5, "#123456": 0.01}, ["#C8102E"], 3.0)
    assert near["consistent"] and len(near["colours"]) == 1                             # 1% = anti-aliasing


def test_font_licence_from_the_font_itself():
    candidates = [Path(p) for p in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                                    "/usr/share/fonts/TTF/DejaVuSans.ttf", "/Library/Fonts/Arial Unicode.ttf")]
    font = next((p for p in candidates if p.is_file()), None)
    if font is None:
        pytest.skip("no known font file on this computer")
    report = checks.font_licence(font)[0]
    assert report["embedding_allowed"] is True and "verdict" in report


def test_brand_kit_pdf(tmp_path):
    from pypdf import PdfReader

    pages, summary = brandkit.build("Forno Rossi", [{"name": "Rosso", "colour": "#C8102E"},
                                                    {"name": "Crema", "colour": "#F5E6C8"}],
                                    tagline="Pane dal 1950", logos=[("primary", _art())],
                                    fonts=[{"name": "Inter", "role": "text"}], rules=["Clear space: the height of R"])
    pdf = brandkit.save_pdf(pages, tmp_path / "kit.pdf", "Forno Rossi")
    assert len(PdfReader(str(pdf)).pages) == summary["pages"] == 6
    assert summary["colours"][0]["hex"] == "#C8102E" and summary["cmyk"] == "naive formula"
    assert all(pair["ratio"] >= 3.0 for pair in summary["accessible_pairs"])
    with pytest.raises(DesignError):
        brandkit.build("", [])


def test_images_load_svg_with_the_builtin_renderer(tmp_path):
    from engine.domains.arts.graphics.images import load, save

    path = tmp_path / "a.svg"
    path.write_text(SVG, encoding="utf-8")
    image, note = asyncio.run(load(path, width=400, renderer="builtin"))
    assert image.width == 400 and "built-in" in note
    jpg = save(image, tmp_path / "a.jpg")
    with Image.open(jpg) as opened:
        assert opened.mode == "RGB"
    with pytest.raises(DesignError):
        save(image, tmp_path / "a.bmp")
    with pytest.raises(DesignError):
        asyncio.run(load(tmp_path / "missing.png"))
