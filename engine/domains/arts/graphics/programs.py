"""
Desktop programs run headless for the design tools, each in the sandbox of engine/formats/common/programs.py (no
network, writes only in a temporary folder, time and output limits): the input is copied in, the output copied out.

  Inkscape     export SVG / PDF / EPS / AI / CDR -> PNG / PDF / EPS / plain SVG, text converted to paths
  Synfig       render a .sif / .sifz / .sfg animation -> GIF / MP4 / PNG frames
  Blender      render a .blend (one frame or the animation) -> PNG frames
  FontForge    convert a font source (.sfd, .ufo, .ttf, .otf) -> TTF / OTF / WOFF / WOFF2
  pyftsubset   (fontTools) a font cut to the characters used -> WOFF2 / WOFF / TTF
  rembg        background removal by its local U2-Net model (~/.u2net, used offline; never downloaded here)
  zbarimg      decode the codes in a picture (QR scannability check)

Programs installed as snap packages cannot start inside bubblewrap: they run under the snap's own confinement
(allow_snap, the input already copied into the work folder), as GIMP does in engine/formats/graphics.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

from engine.domains.arts.graphics import DesignError

TIMEOUT_S = 600
INKSCAPE_OUTPUTS = ("png", "pdf", "eps", "svg")
SYNFIG_OUTPUTS = ("gif", "mp4", "png")
FONT_OUTPUTS = ("ttf", "otf", "woff", "woff2")
REMBG_MODEL_HOME = Path("~/.u2net").expanduser()


def _snap(program: str) -> bool:
    return "/snap/" in str(Path(program).resolve()) or str(program).startswith("/snap/")


def _run(command: list[str], work: Path, program: str, timeout_s: float = TIMEOUT_S, readable=None) -> str:
    from engine.formats.common.programs import ConversionFailed, run_program

    try:
        return run_program(command, work, timeout_s=timeout_s, readable=[work] + list(readable or []),
                           allow_snap=_snap(program))
    except ConversionFailed as exc:
        raise DesignError(f"{Path(program).name} failed: {exc}") from exc


def _collect(work: Path, pattern: str, target_folder: Path, stem: str) -> list[Path]:
    """Copies the files the program wrote (matching pattern) to the outputs folder without replacing anything."""
    from engine.tools.media.subtitles import unique_output

    written = []
    for produced in sorted(work.glob(pattern)):
        target = unique_output(target_folder, f"{stem}_{produced.stem}" if len(list(work.glob(pattern))) > 1
                               else stem, produced.suffix)
        shutil.copyfile(produced, target)
        written.append(target)
    return written


def inkscape_export(program: str, source: Path, fmt: str, outputs: Path, dpi: float | None = None,
                    text_to_path: bool = False) -> tuple[list[Path], str]:
    if fmt not in INKSCAPE_OUTPUTS:
        raise DesignError(f"Inkscape formats: {', '.join(INKSCAPE_OUTPUTS)}")
    with tempfile.TemporaryDirectory(prefix="carlegid-inkscape-") as folder:
        work = Path(folder)
        local = work / f"in{source.suffix.lower()}"
        shutil.copyfile(source, local)
        out = work / f"out.{fmt}"
        command = [program, str(local), f"--export-type={fmt}", f"--export-filename={out}"]
        if dpi:
            command.append(f"--export-dpi={float(dpi):g}")
        if text_to_path:
            command.append("--export-text-to-path")
        if fmt == "svg":
            command.append("--export-plain-svg")
        log = _run(command, work, program)
        if not out.is_file():
            raise DesignError("Inkscape wrote no file" + (f": {log.strip()[:300]}" if log.strip() else ""))
        return _collect(work, f"out.{fmt}", outputs, source.stem), "exported by Inkscape"


def synfig_render(program: str, source: Path, fmt: str, outputs: Path, width: int | None = None,
                  height: int | None = None, fps: float | None = None) -> tuple[list[Path], str]:
    if fmt not in SYNFIG_OUTPUTS:
        raise DesignError(f"Synfig formats: {', '.join(SYNFIG_OUTPUTS)}")
    with tempfile.TemporaryDirectory(prefix="carlegid-synfig-") as folder:
        work = Path(folder)
        local = work / f"in{source.suffix.lower()}"
        shutil.copyfile(source, local)
        target = {"gif": "gif", "mp4": "ffmpeg", "png": "png"}[fmt]
        out = work / f"frame.{fmt}"
        command = [program, str(local), "-t", target, "-o", str(out)]
        if width and height:
            command += ["-w", str(int(width)), "-h", str(int(height))]
        if fps:
            command += ["--fps", f"{float(fps):g}"]
        _run(command, work, program)
        files = _collect(work, f"frame*.{fmt}", outputs, source.stem)
        if not files:
            raise DesignError("Synfig rendered nothing")
        return files, f"rendered by Synfig ({len(files)} file(s))"


def blender_render(program: str, source: Path, outputs: Path, frame: int | None = 1) -> tuple[list[Path], str]:
    """One frame (frame=N) or the whole animation (frame=None) as PNG files, the scene's own settings."""
    with tempfile.TemporaryDirectory(prefix="carlegid-blender-") as folder:
        work = Path(folder)
        local = work / "scene.blend"
        shutil.copyfile(source, local)
        # Blender would run Python scripts stored in the .blend: refused (--disable-autoexec)
        command = [program, "--disable-autoexec", "-noaudio", "-b", str(local), "--python-exit-code", "1",
                   "-o", str(work / "render_####"), "-F", "PNG"]
        command += ["-f", str(int(frame))] if frame is not None else ["-a"]
        _run(command, work, program, timeout_s=TIMEOUT_S * 3)
        files = _collect(work, "render_*.png", outputs, source.stem)
        if not files:
            raise DesignError("Blender rendered nothing")
        return files, f"rendered by Blender ({len(files)} frame(s), scripts in the file not run)"


def fontforge_generate(program: str, source: Path, fmt: str, outputs: Path) -> tuple[list[Path], str]:
    if fmt not in FONT_OUTPUTS:
        raise DesignError(f"font formats: {', '.join(FONT_OUTPUTS)}")
    with tempfile.TemporaryDirectory(prefix="carlegid-fontforge-") as folder:
        work = Path(folder)
        local = work / f"in{source.suffix.lower()}"
        if source.is_dir():                                         # a .ufo source is a folder
            shutil.copytree(source, local)
        else:
            shutil.copyfile(source, local)
        out = work / f"out.{fmt}"
        _run([program, "-lang=ff", "-c", "Open($1); Generate($2)", str(local), str(out)], work, program)
        if not out.is_file():
            raise DesignError("FontForge generated no font")
        return _collect(work, f"out.{fmt}", outputs, source.stem), "generated by FontForge"


def font_subset(program: str, source: Path, outputs: Path, text: str = "", unicodes: str = "",
                fmt: str = "woff2") -> tuple[list[Path], str]:
    if fmt not in ("woff2", "woff", "ttf"):
        raise DesignError("subset formats: woff2, woff, ttf")
    if not text and not unicodes:
        raise DesignError("give the text or the Unicode ranges to keep")
    with tempfile.TemporaryDirectory(prefix="carlegid-subset-") as folder:
        work = Path(folder)
        local = work / f"in{source.suffix.lower()}"
        shutil.copyfile(source, local)
        out = work / f"subset.{fmt}"
        command = [program, str(local), f"--output-file={out}", "--layout-features=*"]
        if fmt != "ttf":
            command.append(f"--flavor={fmt}")
        if text:
            (work / "text.txt").write_text(text, encoding="utf-8")
            command.append(f"--text-file={work / 'text.txt'}")
        if unicodes:
            command.append(f"--unicodes={unicodes}")
        _run(command, work, program)
        if not out.is_file():
            raise DesignError("pyftsubset wrote no font")
        before, after = source.stat().st_size, out.stat().st_size
        return _collect(work, f"subset.{fmt}", outputs, f"{source.stem}_subset"), \
            f"subset by fontTools: {before:,} -> {after:,} bytes"


def rembg_model_ready() -> bool:
    return REMBG_MODEL_HOME.is_dir() and any(REMBG_MODEL_HOME.glob("*.onnx"))


def rembg_remove(program: str, image, model: str = "u2net"):
    """The picture with its background removed (RGBA), by rembg's local model only."""
    from PIL import Image

    if not rembg_model_ready():
        raise DesignError("rembg's model is not on this computer (~/.u2net/*.onnx, about 170 MB). rembg would "
                          "download it on first use: ask the user before downloading it (run `rembg i in.png "
                          "out.png` once with their OK); CarlEgid runs rembg offline only")
    with tempfile.TemporaryDirectory(prefix="carlegid-rembg-") as folder:
        work = Path(folder)
        source, target = work / "in.png", work / "out.png"
        image.convert("RGBA").save(source, "PNG")
        home = work / "home"
        home.mkdir(parents=True, exist_ok=True)
        os.symlink(REMBG_MODEL_HOME, home / ".u2net")
        _run([program, "i", "-m", str(model), str(source), str(target)], work, program,
             readable=[REMBG_MODEL_HOME])
        if not target.is_file():
            raise DesignError("rembg wrote nothing")
        with Image.open(target) as result:
            return result.convert("RGBA")


def zbar_decode(program: str, path: Path) -> list[str]:
    """The texts of the codes zbarimg finds in a picture ([] = nothing decoded)."""
    from engine.formats.common.programs import ConversionFailed, run_program

    with tempfile.TemporaryDirectory(prefix="carlegid-zbar-") as folder:
        work = Path(folder)
        local = work / f"in{path.suffix.lower()}"
        shutil.copyfile(path, local)
        try:
            output = run_program([program, "--raw", "-q", str(local)], work, timeout_s=60, readable=[work])
        except ConversionFailed:
            return []                                          # zbarimg exits 4 when nothing is found
    return [line for line in output.splitlines() if line.strip()]
