"""
L5.3c - the headless design programs (engine/domains/arts/graphics/programs.py) with the sandbox runner faked:

  - Inkscape / Synfig / Blender / FontForge / pyftsubset: the command line built per option, the files the program
    writes copied to the outputs folder (several frames get their own names, nothing replaced), formats refused,
    "wrote nothing" errors and a failing program turned into DesignError;
  - rembg: refused without the local model, run offline with the model linked; zbarimg: codes decoded, nothing found.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image

from engine.domains.arts.graphics import DesignError
from engine.domains.arts.graphics import programs
from engine.formats.common import programs as runner


class FakeRunner:
    """Stands in for run_program: records the call and writes the files a real program would write."""

    def __init__(self, monkeypatch, writes=None, log="", fail=False):
        self.calls = []
        self.writes = writes or (lambda command, work: None)
        self.log, self.fail = log, fail
        monkeypatch.setattr(runner, "run_program", self)

    def __call__(self, command, work, *, timeout_s, readable=None, allow_snap=False, **_):
        self.calls.append({"command": command, "timeout_s": timeout_s, "readable": readable, "snap": allow_snap})
        if self.fail:
            raise runner.ConversionFailed("exit 1: boom")
        self.writes(command, Path(work))
        return self.log


def write_option(prefix: str, content: bytes = b"data"):
    def writes(command, work):
        for part in command:
            if part.startswith(prefix):
                Path(part[len(prefix):]).write_bytes(content)
    return writes


@pytest.fixture
def source(tmp_path):
    path = tmp_path / "Logo.SVG"
    path.write_text("<svg/>", encoding="utf-8")
    return path


@pytest.fixture
def outputs(tmp_path):
    folder = tmp_path / "out"
    folder.mkdir()
    return folder


def test_inkscape_export_plain_svg_with_options(monkeypatch, source, outputs):
    fake = FakeRunner(monkeypatch, write_option("--export-filename="))
    files, note = programs.inkscape_export("/usr/bin/inkscape", source, "svg", outputs, dpi=150, text_to_path=True)
    assert [f.name for f in files] == ["Logo.svg"] and files[0].read_bytes() == b"data"
    assert note == "exported by Inkscape"
    command = fake.calls[0]["command"]
    assert command[1].endswith("in.svg")
    assert {"--export-type=svg", "--export-dpi=150", "--export-text-to-path", "--export-plain-svg"} <= set(command)
    assert fake.calls[0]["snap"] is False
    again, _ = programs.inkscape_export("/usr/bin/inkscape", source, "png", outputs)
    assert again[0].name == "Logo.png"


def test_inkscape_refusals_and_failures(monkeypatch, source, outputs):
    with pytest.raises(DesignError, match="Inkscape formats"):
        programs.inkscape_export("inkscape", source, "jpg", outputs)
    FakeRunner(monkeypatch, log="  warning: font missing \n")
    with pytest.raises(DesignError, match="wrote no file: warning: font missing"):
        programs.inkscape_export("inkscape", source, "pdf", outputs)
    FakeRunner(monkeypatch)
    with pytest.raises(DesignError, match=r"^Inkscape wrote no file$"):
        programs.inkscape_export("inkscape", source, "pdf", outputs)
    FakeRunner(monkeypatch, fail=True)
    with pytest.raises(DesignError, match="inkscape failed: exit 1"):
        programs.inkscape_export("/opt/inkscape", source, "pdf", outputs)


def test_snap_programs_run_under_their_own_confinement(monkeypatch, source, outputs):
    fake = FakeRunner(monkeypatch, write_option("--export-filename="))
    programs.inkscape_export("/snap/bin/inkscape", source, "eps", outputs)
    assert fake.calls[0]["snap"] is True


def test_synfig_frames_are_collected_with_their_own_names(monkeypatch, tmp_path, outputs):
    anim = tmp_path / "walk.sifz"
    anim.write_bytes(b"sif")

    def writes(command, work):
        for index in (1, 2, 3):
            (work / f"frame.{index:04d}.png").write_bytes(b"png")

    fake = FakeRunner(monkeypatch, writes)
    files, note = programs.synfig_render("synfig", anim, "png", outputs, width=320, height=200, fps=12.5)
    assert [f.name for f in files] == ["walk_frame.0001.png", "walk_frame.0002.png", "walk_frame.0003.png"]
    assert note == "rendered by Synfig (3 file(s))"
    command = fake.calls[0]["command"]
    assert command[2:4] == ["-t", "png"] and ["-w", "320", "-h", "200"] == command[6:10]
    assert command[-2:] == ["--fps", "12.5"]


def test_synfig_mp4_target_and_errors(monkeypatch, tmp_path, outputs):
    anim = tmp_path / "a.sif"
    anim.write_bytes(b"sif")
    fake = FakeRunner(monkeypatch, lambda command, work: (work / "frame.mp4").write_bytes(b"mp4"))
    files, _ = programs.synfig_render("synfig", anim, "mp4", outputs, width=320)       # no height: size ignored
    assert files[0].name == "a.mp4" and "-w" not in fake.calls[0]["command"]
    assert fake.calls[0]["command"][3] == "ffmpeg"
    with pytest.raises(DesignError, match="Synfig formats"):
        programs.synfig_render("synfig", anim, "avi", outputs)
    FakeRunner(monkeypatch)
    with pytest.raises(DesignError, match="rendered nothing"):
        programs.synfig_render("synfig", anim, "gif", outputs)


def test_blender_one_frame_and_animation(monkeypatch, tmp_path, outputs):
    scene = tmp_path / "scene.blend"
    scene.write_bytes(b"BLENDER")
    fake = FakeRunner(monkeypatch, lambda command, work: (work / "render_0005.png").write_bytes(b"png"))
    files, note = programs.blender_render("blender", scene, outputs, frame=5)
    assert files[0].name == "scene.png" and "scripts in the file not run" in note
    command = fake.calls[0]["command"]
    assert "--disable-autoexec" in command and command[-2:] == ["-f", "5"]
    assert fake.calls[0]["timeout_s"] == programs.TIMEOUT_S * 3
    programs.blender_render("blender", scene, outputs, frame=None)
    assert fake.calls[1]["command"][-1] == "-a"
    FakeRunner(monkeypatch)
    with pytest.raises(DesignError, match="Blender rendered nothing"):
        programs.blender_render("blender", scene, outputs)


def test_fontforge_file_and_ufo_folder(monkeypatch, tmp_path, outputs):
    def writes(command, work):
        assert Path(command[4]).exists()
        Path(command[5]).write_bytes(b"font")

    fake = FakeRunner(monkeypatch, writes)
    sfd = tmp_path / "Sans.sfd"
    sfd.write_text("SplineFontDB", encoding="utf-8")
    files, note = programs.fontforge_generate("fontforge", sfd, "otf", outputs)
    assert files[0].name == "Sans.otf" and note == "generated by FontForge"
    ufo = tmp_path / "Serif.ufo"
    (ufo / "glyphs").mkdir(parents=True)
    (ufo / "metainfo.plist").write_text("<plist/>", encoding="utf-8")
    files, _ = programs.fontforge_generate("fontforge", ufo, "ttf", outputs)
    assert files[0].name == "Serif.ttf"
    assert fake.calls[0]["command"][1:4] == ["-lang=ff", "-c", "Open($1); Generate($2)"]
    with pytest.raises(DesignError, match="font formats"):
        programs.fontforge_generate("fontforge", sfd, "pfb", outputs)
    FakeRunner(monkeypatch)
    with pytest.raises(DesignError, match="generated no font"):
        programs.fontforge_generate("fontforge", sfd, "ttf", outputs)


def test_font_subset_text_and_unicodes(monkeypatch, tmp_path, outputs):
    font = tmp_path / "Body.ttf"
    font.write_bytes(b"x" * 5000)
    seen = {}

    def writes(command, work):
        text_file = next((p for p in command if p.startswith("--text-file=")), None)
        seen["text"] = Path(text_file.split("=", 1)[1]).read_text(encoding="utf-8") if text_file else None
        Path(next(p for p in command if p.startswith("--output-file=")).split("=", 1)[1]).write_bytes(b"y" * 1200)

    fake = FakeRunner(monkeypatch, writes)
    files, note = programs.font_subset("pyftsubset", font, outputs, text="Ciao è", unicodes="U+0020-007E")
    assert files[0].name == "Body_subset.woff2" and seen["text"] == "Ciao è"
    assert note == "subset by fontTools: 5,000 -> 1,200 bytes"
    command = fake.calls[0]["command"]
    assert "--flavor=woff2" in command and "--unicodes=U+0020-007E" in command
    programs.font_subset("pyftsubset", font, outputs, unicodes="U+0041", fmt="ttf")
    assert not any(p.startswith("--flavor") for p in fake.calls[1]["command"]) and seen["text"] is None
    with pytest.raises(DesignError, match="subset formats"):
        programs.font_subset("pyftsubset", font, outputs, text="a", fmt="otf")
    with pytest.raises(DesignError, match="give the text"):
        programs.font_subset("pyftsubset", font, outputs)
    FakeRunner(monkeypatch)
    with pytest.raises(DesignError, match="wrote no font"):
        programs.font_subset("pyftsubset", font, outputs, text="a")


def test_rembg_refused_without_the_local_model(monkeypatch, tmp_path):
    monkeypatch.setattr(programs, "REMBG_MODEL_HOME", tmp_path / "missing")
    assert programs.rembg_model_ready() is False
    with pytest.raises(DesignError, match="ask the user before downloading"):
        programs.rembg_remove("rembg", Image.new("RGB", (4, 4)))
    empty = tmp_path / "u2net"
    empty.mkdir()
    monkeypatch.setattr(programs, "REMBG_MODEL_HOME", empty)
    assert programs.rembg_model_ready() is False


def test_rembg_runs_offline_with_the_model(monkeypatch, tmp_path):
    model_home = tmp_path / "u2net"
    model_home.mkdir()
    (model_home / "u2net.onnx").write_bytes(b"onnx")
    monkeypatch.setattr(programs, "REMBG_MODEL_HOME", model_home)
    assert programs.rembg_model_ready() is True

    def writes(command, work):
        assert (work / "home" / ".u2net").resolve() == model_home
        with Image.open(command[-2]) as picture:
            picture.putalpha(0)
            picture.save(command[-1])

    fake = FakeRunner(monkeypatch, writes)
    result = programs.rembg_remove("rembg", Image.new("RGB", (3, 2), "red"), model="isnet")
    assert result.mode == "RGBA" and result.size == (3, 2) and result.getpixel((0, 0))[3] == 0
    assert fake.calls[0]["command"][:4] == ["rembg", "i", "-m", "isnet"]
    assert model_home in fake.calls[0]["readable"]
    FakeRunner(monkeypatch)
    with pytest.raises(DesignError, match="rembg wrote nothing"):
        programs.rembg_remove("rembg", Image.new("RGB", (2, 2)))


def test_zbar_decode(monkeypatch, tmp_path):
    picture = tmp_path / "code.PNG"
    picture.write_bytes(b"png")
    fake = FakeRunner(monkeypatch, log="https://example.org\n\nSECOND\n")
    assert programs.zbar_decode("zbarimg", picture) == ["https://example.org", "SECOND"]
    assert fake.calls[0]["command"][-1].endswith("in.png") and fake.calls[0]["timeout_s"] == 60
    FakeRunner(monkeypatch, fail=True)
    assert programs.zbar_decode("zbarimg", picture) == []
