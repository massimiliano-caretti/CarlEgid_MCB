"""
An engraved PDF (and PNG pages) of a score, made by a notation program when one is installed (CarlEgid never installs
one; without it the score files, the MIDI, the piano roll and the WAV are still made, and the message says what to
install).

  LilyPond    musicxml2ly (shipped with LilyPond, next to the lilypond program) turns the MusicXML into a .ly file,
              then lilypond -s --pdf / --png engraves it; with notation.lilypond_source: carlegid the .ly CarlEgid
              writes itself (engine/formats/notation/lilypond.py: verses, choir staves, chord names) is engraved instead
  MuseScore   mscore -o score.pdf score.musicxml, with QT_QPA_PLATFORM=offscreen (no window)

Where the programs are looked for: the paths in the settings (notation.lilypond, notation.musescore), the PATH,
then the usual install folders: ~/.local/opt/<program>*/bin (the LilyPond release archives unpack there),
~/.local/bin, /opt/<program>*/bin, the macOS application bundles and the Windows program folders.

How they run: engine/knowledge/format_programs.run_program (the task sandbox: network off, only a fresh temporary
folder writable, the program's install folder readable, resource limits and a timeout). Only the MusicXML CarlEgid
wrote is given to them.
"""

from __future__ import annotations

import glob
import os
import shutil
import tempfile
from pathlib import Path

ENGRAVERS = ("lilypond", "musescore")
MUSESCORE_NAMES = ("mscore", "musescore", "mscore4portable", "musescore4", "MuseScore4", "mscore3", "musescore3",
                   "MuseScore3")
MAC_MUSESCORE = ("/Applications/MuseScore 4.app/Contents/MacOS/mscore", "/Applications/MuseScore 3.app/Contents/MacOS/mscore")
WINDOWS_MUSESCORE = (r"C:\Program Files\MuseScore 4\bin\MuseScore4.exe", r"C:\Program Files\MuseScore 3\bin\MuseScore3.exe")
MAC_LILYPOND = ("/Applications/LilyPond.app/Contents/Resources/bin/lilypond",)


class EngraveUnavailable(ValueError):
    """No engraving program on this computer (the text says what to install)."""


class EngraveFailed(ValueError):
    """The program ran but made no PDF (the text has the end of its output)."""


def _executable(path: str | os.PathLike) -> str | None:
    path = Path(path).expanduser()
    return str(path) if path.is_file() and os.access(path, os.X_OK) else None


def _search(names: tuple[str, ...], folder_patterns: tuple[str, ...], fixed: tuple[str, ...]) -> str | None:
    for name in names:
        found = shutil.which(name)
        if found:
            return found
    for pattern in folder_patterns:
        for folder in sorted(glob.glob(os.path.expanduser(pattern)), reverse=True):     # newest version first
            for name in names:
                found = _executable(Path(folder) / name)
                if found:
                    return found
    return next((found for found in (_executable(p) for p in fixed) if found), None)


def find_lilypond(configured: str = "") -> str | None:
    if configured:
        return _executable(configured)
    return _search(("lilypond",), ("~/.local/opt/lilypond*/bin", "~/.local/bin", "/opt/lilypond*/bin"), MAC_LILYPOND)


def find_musescore(configured: str = "") -> str | None:
    if configured:
        return _executable(configured)
    return _search(MUSESCORE_NAMES, ("~/.local/opt/musescore*/bin", "~/.local/opt/MuseScore*/bin", "~/.local/bin",
                                     "/opt/musescore*/bin", "/opt/MuseScore*/bin"), MAC_MUSESCORE + WINDOWS_MUSESCORE)


def find_engraver(settings) -> tuple[str, str] | None:
    """(kind, program) of the engraver to use, following notation.engraver (auto | lilypond | musescore | none)."""
    choice = str(getattr(settings, "engraver", "auto") or "auto").lower()
    if choice == "none":
        return None
    order = ENGRAVERS if choice == "auto" else (choice,)
    for kind in order:
        if kind == "lilypond":
            program = find_lilypond(getattr(settings, "lilypond", ""))
            if program and _musicxml2ly(program):
                return kind, program
        elif kind == "musescore":
            program = find_musescore(getattr(settings, "musescore", ""))
            if program:
                return kind, program
    return None


def _musicxml2ly(lilypond: str) -> str | None:
    beside = _executable(Path(lilypond).parent / "musicxml2ly")
    return beside or shutil.which("musicxml2ly")


def missing_message() -> str:
    from engine.formats.common.programs import _linux_distro
    import sys

    if sys.platform == "darwin":
        hint = "brew install lilypond, or MuseScore from musescore.org"
    elif sys.platform.startswith("win"):
        hint = "winget install MuseScore.MuseScore, or LilyPond from lilypond.org"
    else:
        distro = _linux_distro()
        if any(word in distro for word in ("debian", "ubuntu")):
            hint = "sudo apt install lilypond (or musescore3)"
        elif any(word in distro for word in ("fedora", "rhel")):
            hint = "sudo dnf install lilypond (or musescore)"
        else:
            hint = "install LilyPond (lilypond.org) or MuseScore (musescore.org)"
    return ("No engraved PDF: it needs LilyPond or MuseScore, and neither is installed on this computer "
            f"({hint}; or set notation.lilypond / notation.musescore to the program). The MusicXML file opens in "
            "MuseScore, Finale, Sibelius, Dorico and most notation programs, which print it.")


def _install_root(program: str) -> Path:
    real = Path(os.path.realpath(program)).parent
    return real.parent if real.name == "bin" else real


MAX_PAGES = 40
PNG_DPI = 110


def engrave(musicxml: Path, outputs: Path, stem: str, settings, kinds: tuple[str, ...] = ("pdf",),
            timeout_s: float = 180.0, ly_text: str | None = None) -> tuple[list[Path], str]:
    """
    The engraved score from a MusicXML file: <stem>.pdf and / or PNG pages (<stem>.png, or <stem>_page1.png...
    when there are several) in `outputs`. Returns (files, program label); EngraveUnavailable / EngraveFailed.
    """
    from engine.core.platform.os_support import is_windows
    from engine.formats.common.programs import ConversionFailed, run_program
    from engine.formats.common.safety import UnsafeDocument

    kinds = tuple(k for k in kinds if k in ("pdf", "png")) or ("pdf",)
    found = find_engraver(settings)
    if found is None:
        raise EngraveUnavailable(missing_message())
    kind, program = found
    root = _install_root(program)
    with tempfile.TemporaryDirectory(prefix="carlegid-engrave-") as folder:
        work = Path(folder)
        source = work / "score.musicxml"
        shutil.copyfile(musicxml, source)
        log = ""
        try:
            if kind == "lilypond":
                if ly_text:
                    (work / "score.ly").write_text(ly_text, encoding="utf-8")
                else:
                    converter = _musicxml2ly(program)
                    run_program([converter, "--output=score.ly", str(source)], work, timeout_s=timeout_s,
                                readable=[root, _install_root(converter)])
                # -s: silent; one run makes every format asked
                formats = [f"--{k}" for k in kinds] + ([f"-dresolution={PNG_DPI}"] if "png" in kinds else [])
                log = run_program([program, "-s", *formats, "-o", str(work / "score"), str(work / "score.ly")], work,
                                  timeout_s=timeout_s, readable=[root])
                label = "LilyPond"
            else:
                # no window: Qt's offscreen platform (env sets it without touching the sandbox's environment;
                # Windows has no /usr/bin/env: the variable goes into the program's environment instead)
                for wanted in kinds:
                    arguments = [program, "-o", str(work / f"score.{wanted}"), str(source)]
                    if is_windows():
                        log = run_program(arguments, work, timeout_s=timeout_s, readable=[root],
                                          extra_env={"QT_QPA_PLATFORM": "offscreen"})
                    else:
                        log = run_program(["/usr/bin/env", "QT_QPA_PLATFORM=offscreen", *arguments], work,
                                          timeout_s=timeout_s, readable=[root])
                label = "MuseScore"
        except (ConversionFailed, UnsafeDocument) as exc:
            raise EngraveFailed(f"{kind} could not engrave the score: {exc}") from exc
        files: list[Path] = []
        outputs.mkdir(parents=True, exist_ok=True)
        if "pdf" in kinds:
            made = work / "score.pdf"
            if not made.is_file() or made.stat().st_size < 100:
                raise EngraveFailed(f"{kind} made no PDF: {log.strip()[-300:] or 'no output'}")
            files.append(Path(shutil.copyfile(made, outputs / f"{stem}.pdf")))
        if "png" in kinds:
            pages = sorted((p for p in work.glob("score*.png") if p.stat().st_size > 0),
                           key=lambda p: (len(p.name), p.name))[:MAX_PAGES]
            if not pages:
                raise EngraveFailed(f"{kind} made no PNG: {log.strip()[-300:] or 'no output'}")
            for number, page in enumerate(pages, 1):
                name = f"{stem}.png" if len(pages) == 1 else f"{stem}_page{number}.png"
                files.append(Path(shutil.copyfile(page, outputs / name)))
    return files, label


def engrave_pdf(musicxml: Path, target: Path, settings, timeout_s: float = 180.0) -> tuple[Path, str]:
    """The PDF at `target` from a MusicXML file; (pdf, program label). EngraveUnavailable / EngraveFailed."""
    files, label = engrave(musicxml, target.parent, target.stem, settings, ("pdf",), timeout_s)
    return files[0], label
