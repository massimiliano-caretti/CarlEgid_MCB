"""
Whole-slide images (engine/formats/scientific_files/slides.py, read_slide): openslide and tifffile readings, the pyramidal-TIFF test,
tissue fraction and H&E check, and the health-data rules: label / macro images never read unless asked, identifying
properties masked unless asked, the chat marked.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest

tifffile = pytest.importorskip("tifffile")

from engine.core.settings import ScienceSettings  # noqa: E402
from engine.formats.health.privacy import NOT_A_MEDICAL_DEVICE, health_data_marked  # noqa: E402
from engine.formats.scientific_files import slides  # noqa: E402
from engine.formats.scientific_files.describe import describe  # noqa: E402
from engine.formats.scientific_files.detect import science_family  # noqa: E402

SECRETS = ("ROSSI", "MARIO", "12345", "bianchi", "01/02/24")
PINK, PURPLE, LABEL_RED = (200, 120, 180), (90, 60, 150), (255, 0, 0)


def tissue(height: int, width: int, colour=PINK, nuclei=PURPLE, seed: int = 0) -> np.ndarray:
    rng = np.random.default_rng(seed)
    image = np.full((height, width, 3), 245, np.uint8)
    yy, xx = np.mgrid[0:height, 0:width]
    blob = ((yy - height / 2) ** 2 / (height / 3) ** 2 + (xx - width / 2) ** 2 / (width / 3) ** 2) < 1
    image[blob] = colour
    image[blob & (rng.random((height, width)) < 0.2)] = nuclei
    return image


def write_svs(path: Path, colour=PINK, nuclei=PURPLE) -> Path:
    """An Aperio-like SVS: tiled baseline with the identifying description, thumbnail, a level, label, macro."""
    base = tissue(1024, 1024, colour, nuclei)
    description = ("Aperio Image Library v12.0.0\r\n1024x1024 [0,0 1024x1024] (256x256) RAW/RGB|AppMag = 20|"
                   "MPP = 0.5|Filename = 12345_ROSSI_MARIO|User = dr.bianchi|Date = 01/02/24")
    with tifffile.TiffWriter(path) as writer:
        options = {"photometric": "rgb", "metadata": None}
        writer.write(base, tile=(256, 256), description=description, **options)
        writer.write(base[::8, ::8].copy(), description="Aperio Image Library v12.0.0\r\nthumb", **options)
        writer.write(base[::4, ::4].copy(), tile=(128, 128), description="Aperio Image Library v12.0.0\r\nlevel",
                     **options)
        writer.write(np.full((100, 100, 3), LABEL_RED, np.uint8), subfiletype=1,
                     description="Aperio Image Library v12.0.0\r\nlabel 100x100", **options)
        writer.write(np.full((100, 200, 3), (0, 255, 0), np.uint8), subfiletype=9,
                     description="Aperio Image Library v12.0.0\r\nmacro 200x100", **options)
    return path


def write_ome_pyramid(path: Path) -> Path:
    base = tissue(1024, 1024)
    with tifffile.TiffWriter(path, ome=True) as writer:
        writer.write(base, tile=(256, 256), subifds=2, photometric="rgb", metadata={"PhysicalSizeX": 0.25})
        writer.write(base[::2, ::2].copy(), tile=(256, 256), subfiletype=1, photometric="rgb", metadata=None)
        writer.write(base[::4, ::4].copy(), tile=(256, 256), subfiletype=1, photometric="rgb", metadata=None)
    return path


@pytest.fixture(params=["openslide", "tifffile"])
def reader(request, monkeypatch):
    if request.param == "openslide":
        if slides._openslide() is None:
            pytest.skip("openslide not installed")
    else:
        monkeypatch.setattr(slides, "_openslide", lambda: None)
    return request.param


def test_svs_described_without_identifiers_or_label(tmp_path, reader):
    path = write_svs(tmp_path / "case.svs")
    assert science_family(path) == "slide"
    outputs = tmp_path / "outputs"
    text, files = describe(path, ScienceSettings(), outputs)
    assert "vendor aperio" in text and "1,024 x 1,024 pixels at level 0" in text and "Levels: 2" in text
    assert "Microns per pixel: 0.5" in text and "Objective power: 20" in text
    assert "label" in text.lower() and "macro" in text.lower() and "not read" in text
    for secret in SECRETS:
        assert secret not in text, secret
    assert "present (masked)" in text and "aperio.Filename" in text
    assert [f.name for f in files] == ["case_thumbnail.png"] and sorted(p.name for p in outputs.iterdir()) == [
        "case_thumbnail.png"]                                   # nothing but the thumbnail was saved
    from PIL import Image

    thumbnail = np.asarray(Image.open(files[0]).convert("RGB")).reshape(-1, 3)
    assert not np.any(np.all(thumbnail == LABEL_RED, axis=1))  # the thumbnail is the tissue, not the label
    assert "Tissue fraction (approximate, thumbnail): " in text
    fraction = float(text.split("Tissue fraction (approximate, thumbnail): ")[1].split("%")[0])
    assert 25 < fraction < 45                                  # the ellipse covers pi/9 = 35% of the slide
    assert "H&E-like colour profile: yes" in text


def test_identifiers_shown_only_when_asked(tmp_path, reader):
    path = write_svs(tmp_path / "case.svs")
    text, _ = describe(path, ScienceSettings(), None, show_identifiers=True)
    assert "12345_ROSSI_MARIO" in text and "dr.bianchi" in text


def test_not_h_and_e(tmp_path, reader):
    path = write_svs(tmp_path / "green.svs", colour=(120, 200, 120), nuclei=(60, 140, 60))
    text, _ = describe(path, ScienceSettings(), tmp_path / "outputs")
    assert "H&E-like colour profile: no" in text


def test_ome_pyramid_and_plain_tiff(tmp_path):
    path = write_ome_pyramid(tmp_path / "scan.ome.tif")
    assert science_family(path) == "slide"
    text, _ = describe(path, ScienceSettings(), None)
    assert "vendor ome-tiff" in text and "Levels: 3" in text and "Microns per pixel: 0.25" in text
    plain = tmp_path / "photo.tif"
    tifffile.imwrite(plain, tissue(64, 64))
    assert science_family(plain) is None                       # an ordinary TIFF stays with the graphics reader
    geo = tmp_path / "map.tif"
    with tifffile.TiffWriter(geo) as writer:
        writer.write(tissue(512, 512), tile=(128, 128), extratags=[(33550, 12, 3, (1.0, 1.0, 0.0), False)])
        writer.write(tissue(128, 128), tile=(128, 128), subfiletype=1)
    assert science_family(geo) is None                         # a cloud-optimised GeoTIFF is a map, not a slide


def test_mrxs_without_openslide_says_what_to_install(tmp_path, monkeypatch):
    from engine.formats.scientific_files import ScienceError

    monkeypatch.setattr(slides, "_openslide", lambda: None)
    path = tmp_path / "slide.mrxs"
    path.write_bytes(b"not really")
    with pytest.raises(ScienceError, match="openslide"):
        describe(path, ScienceSettings(), None)


# --------------------------------------------------------------------------- #
# Tools: inspect_file, read_slide, the upload line
# --------------------------------------------------------------------------- #

def make_context(services, conversation_id: str):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        return None

    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit)


def test_inspect_file_marks_the_chat_and_masks(services, tmp_path):
    from engine.tools.files.inspect import InspectFileTool
    from engine.tools.media.understanding import SummarizeDocumentTool

    path = write_svs(tmp_path / "case.svs")
    for number, tool in enumerate((InspectFileTool(), SummarizeDocumentTool())):
        chat = f"slide-chat-{number}"
        result = asyncio.run(tool.run({"path": str(path)}, make_context(services, chat)))
        assert result.ok, result.output
        assert result.output.startswith(NOT_A_MEDICAL_DEVICE) and health_data_marked(chat)
        for secret in SECRETS:
            assert secret not in result.output
        assert [f.name for f in result.files] == ["case_thumbnail.png"]


def test_read_slide_associated_images_only_on_request(services, tmp_path):
    from PIL import Image

    from engine.tools.formats.scientific_files import ReadSlideTool

    path = write_svs(tmp_path / "case.svs")
    context = make_context(services, "slide-read")
    plain = asyncio.run(ReadSlideTool().run({"path": str(path)}, context))
    assert plain.ok and [f.name for f in plain.files] == ["case_thumbnail.png"]
    asked = asyncio.run(ReadSlideTool().run({"path": str(path), "associated_images": ["label"]}, context))
    assert asked.ok and "saved ONLY because the user asked" in asked.output
    label = [f for f in asked.files if "label" in f.name]
    assert len(label) == 1 and np.all(np.asarray(Image.open(label[0]).convert("RGB"))[0, 0] == LABEL_RED)
    assert (context.workspace / "outputs" / "case_thumbnail.png").exists()         # never overwritten
    assert (context.workspace / "outputs" / "case_thumbnail_2.png").exists()
    shown = asyncio.run(ReadSlideTool().run({"path": str(path), "show_identifiers": True}, context))
    assert "12345_ROSSI_MARIO" in shown.output
    other = tmp_path / "notes.txt"
    other.write_text("hello")
    assert "is not a whole-slide image" in asyncio.run(ReadSlideTool().run({"path": str(other)}, context)).output


def test_upload_line_without_identifiers(services, tmp_path):
    from engine.api.routes.files.files import describe_science_upload, upload_describers

    assert describe_science_upload in upload_describers()
    path = write_svs(tmp_path / "case.svs")
    info = services.files.save_bytes("upload-slide", "case.svs", path.read_bytes())
    described = asyncio.run(describe_science_upload(services, info))["description"]
    assert described.startswith("Whole-slide image (aperio): 1,024x1,024, 2 levels, 0.5 µm/px, 20x")
    for secret in SECRETS:
        assert secret not in described
    assert health_data_marked("upload-slide")
    services.settings.science.describe_attachments = False
    info = services.files.save_bytes("upload-slide-off", "case.svs", path.read_bytes())
    assert asyncio.run(describe_science_upload(services, info))["description"] is None
    assert health_data_marked("upload-slide-off")                # marked even without the description
