"""
Optical music recognition (OMR): a scanned or photographed page of sheet music (PDF, PNG, JPEG, TIFF) to MusicXML
through Audiveris, when it is installed (CarlEgid never installs it; without it create_score says what
to install).

Where Audiveris is looked for: the setting notation.audiveris (a path, or a program name), the PATH and the extra
program folders (engine/core/program_paths.which), then the usual install places: an unpacked .deb in
~/.local/opt/audiveris*/opt/audiveris/bin/Audiveris (or ~/.local/opt/audiveris*/bin), /opt/audiveris/bin, the macOS
application bundle and the Windows program folders.

How it runs: `Audiveris -batch -export -output <folder> <input>` through engine/knowledge/format_programs.run_program
(the task sandbox: network off, only a fresh temporary folder writable, Audiveris's own folder readable, resource
limits and the notation.omr_timeout_s timeout). Only a copy of the input is given to it; it writes <name>.mxl (one
per movement when the book has several), read back with engine/formats/notation's MusicXML reader.

Recognition makes mistakes (a missed accidental, a wrong rhythm, a misread clef or lyric): every caller says so and
asks to check the result against the original. Pages scanned below about 300 DPI are often refused ("interline too
low"): the error says to scan again at 300 DPI.
"""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

OMR_SUFFIXES = (".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")
AUDIVERIS_NAMES = ("Audiveris", "audiveris")
AUDIVERIS_FOLDERS = ("~/.local/opt/audiveris*/opt/audiveris/bin", "~/.local/opt/audiveris*/bin",
                     "~/.local/opt/Audiveris*/bin", "/opt/audiveris/bin", "/opt/audiveris*/opt/audiveris/bin",
                     "/opt/audiveris*/bin", "/usr/local/opt/audiveris/bin")
AUDIVERIS_FIXED = ("/Applications/Audiveris.app/Contents/MacOS/Audiveris",
                   r"C:\Program Files\Audiveris\Audiveris.exe", r"C:\Program Files\Audiveris\bin\Audiveris.exe")
MAX_MOVEMENTS = 20
CHECK_NOTICE = ("Optical music recognition can contain errors (wrong or missing notes, accidentals, rhythms, clefs, "
                "lyrics): check the result against the original before using it.")


class OmrUnavailable(ValueError):
    """Audiveris is not installed (the text says how to install it)."""


class OmrFailed(ValueError):
    """Audiveris ran but recognised no score (the text says why, from its log)."""


def is_omr_input(path: Path) -> bool:
    return Path(path).suffix.lower() in OMR_SUFFIXES


def find_audiveris(configured: str = "") -> str | None:
    from engine.core.platform.program_paths import find_configured, find_installed

    if configured:
        return find_configured(configured)
    return find_installed(AUDIVERIS_NAMES, AUDIVERIS_FOLDERS, AUDIVERIS_FIXED)


def missing_message() -> str:
    import sys

    if sys.platform == "darwin":
        hint = "the Audiveris .dmg from github.com/Audiveris/audiveris/releases"
    elif sys.platform.startswith("win"):
        hint = "the Audiveris installer from github.com/Audiveris/audiveris/releases"
    else:
        hint = ("the Audiveris .deb / .rpm / flatpak from github.com/Audiveris/audiveris/releases (a .deb can also "
                "be unpacked without administrator rights: dpkg-deb -x Audiveris*.deb ~/.local/opt/audiveris)")
    return ("No sheet-music recognition: it needs Audiveris, which is not installed on this computer "
            f"({hint}; or set notation.audiveris to the program). A score file (MusicXML, MEI, ABC...) can be read "
            "directly instead.")


def _install_root(program: str) -> Path:
    """Audiveris's own folder (bin/ with lib/ and its Java runtime beside it), readable inside the sandbox."""
    import os

    real = Path(os.path.realpath(program)).parent
    return real.parent if real.name == "bin" else real


def _reason(log: str) -> str:
    """A readable reason from the end of Audiveris's log."""
    lowered = log.lower()
    if "interline" in lowered or "resolution" in lowered:
        return ("the page resolution is too low for recognition (the staff lines are too close together): scan or "
                "photograph it again at about 300 DPI, flat and well lit")
    if "no staff" in lowered or "sheet ignored" in lowered or "created scores: []" in lowered:
        return "no staff lines were found on the page (is it sheet music, and is the whole page visible and sharp?)"
    tail = " ".join(line.strip() for line in log.strip().splitlines()[-4:])
    return tail[-400:] or "no output"


def recognize(source: Path, settings, timeout_s: float | None = None) -> tuple[list[Path], str, Path]:
    """
    Runs Audiveris on a copy of `source` in a fresh temporary folder. Returns (the .mxl files it wrote, the program
    path, the temporary folder: the caller removes it with shutil.rmtree when it has read the files).
    OmrUnavailable / OmrFailed.
    """
    from engine.formats.common.programs import ConversionFailed, run_program
    from engine.formats.common.safety import UnsafeDocument

    program = find_audiveris(str(getattr(settings, "audiveris", "") or ""))
    if program is None:
        raise OmrUnavailable(missing_message())
    source = Path(source)
    timeout = float(timeout_s or getattr(settings, "omr_timeout_s", 600) or 600)
    work = Path(tempfile.mkdtemp(prefix="carlegid-omr-"))
    try:
        # a plain name: the program never sees the user's file name or folder
        page = work / f"page{source.suffix.lower()}"
        shutil.copyfile(source, page)
        out = work / "out"
        out.mkdir()
        log = ""
        try:
            log = run_program([program, "-batch", "-export", "-output", str(out), str(page)], work, timeout_s=timeout,
                              readable=[_install_root(program)])
        except (ConversionFailed, UnsafeDocument) as exc:
            log = str(exc)
            for item in out.glob("*.log"):
                try:
                    log += "\n" + item.read_text(encoding="utf-8", errors="replace")[-20000:]
                except OSError:
                    pass
            if "timed out" in str(exc):
                raise OmrFailed(f"Audiveris did not finish within {timeout:.0f} s (notation.omr_timeout_s)") from exc
            raise OmrFailed(f"Audiveris recognised no score: {_reason(log)}") from exc
        made = sorted(out.rglob("*.mxl"))[:MAX_MOVEMENTS]
        if not made:
            for item in out.glob("*.log"):
                try:
                    log += "\n" + item.read_text(encoding="utf-8", errors="replace")[-20000:]
                except OSError:
                    pass
            raise OmrFailed(f"Audiveris recognised no score: {_reason(log)}")
        return made, program, work
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise


def recognize_scores(source: Path, settings, max_notes: int = 200_000):
    """
    The scores Audiveris recognises on the page(s) of `source` (one per movement) and the bytes of each .mxl it
    wrote: ([Score], [bytes]). OmrUnavailable / OmrFailed / NotationError.
    """
    from engine.formats.notation.musicxml import read_musicxml

    files, _, work = recognize(source, settings)
    try:
        scores, raw = [], []
        for item in files:
            score = read_musicxml(item, max_notes)
            score.source_format = "MusicXML recognised by Audiveris"
            if not score.title:
                score.title = Path(source).stem.replace("_", " ")[:120]
            scores.append(score)
            raw.append(item.read_bytes())
        return scores, raw
    finally:
        shutil.rmtree(work, ignore_errors=True)
