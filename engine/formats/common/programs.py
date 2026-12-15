"""
External programs that read document formats Python cannot: every one is optional, detected, never installed.

  libreoffice   soffice --headless --convert-to: legacy Office (doc, xls, ppt), WordPerfect, Works, Write, Lotus,
                StarOffice, Visio, Publisher, Apple Pages / Numbers / Keynote (libetonyek)... converted to OpenDocument
                (odt / ods / odp / odg), then read by the pure-Python ODF readers
  calibre       ebook-convert: MOBI / AZW3 compressed with HUFF/CDIC, LIT, LRF, eReader PDB, RB, SNB, TCR, PML, AZW4,
                DjVu, CHM (fallback): converted to EPUB, then read by the EPUB reader
  mupdf         mutool draw -F txt: XPS / OXPS (and MOBI, FB2, CBZ as a fallback), one text file per page
  djvulibre     djvutxt: the text layer of DjVu documents, page by page (djvutxt -detail=page)
  readpst       Outlook .pst / .ost converted to one mbox per folder (engine/formats/pim/mbox.py)
  7z            CHM help files are extracted by the safe extractor (engine/tools/files/inspect.py) with 7-Zip

How a program runs (run_program): the input is untrusted, so
  - the task sandbox of the agent's code (engine/sandbox/core/): file system read-only, HOME hidden, the input
    file bound read-only, a fresh temporary folder as the only writable place, NO network, private /tmp; without
    bubblewrap the resource limits still apply (logged once);
  - resource limits (memory, CPU time, processes, largest file written) and a wall-clock timeout that grows with
    the size of the input (CONVERT_BASE_S + CONVERT_PER_MB_S per MB, at most CONVERT_MAX_S); the output folder is
    watched and the program killed beyond MAX_OUTPUT_BYTES;
  - LibreOffice runs with its own throw-away profile (-env:UserInstallation) whose settings disable every macro
    (DisableMacrosExecution, MacroSecurityLevel 3) and never recalculate or update external links: document macros
    never run;
  - a minimal environment (PATH, locale, HOME and TMPDIR inside the temporary folder).
CarlEgid never tries to remove DRM: programs are only asked to read files their owner can read.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

from engine.core.platform import processes
from engine.core.platform.program_paths import which
from engine.formats.common.safety import FormatUnavailable, UnsafeDocument
from engine.formats.common.budget import check_size

logger = logging.getLogger(__name__)

CONVERT_BASE_S = 120                  # wall-clock time of a conversion: base + per MB of input, capped
CONVERT_PER_MB_S = 3
CONVERT_MAX_S = 900
MAX_INPUT_BYTES = 1024 * 1024 * 1024  # inputs larger than this are not handed to a program
MAX_OUTPUT_BYTES = 512 * 1024 * 1024  # everything a conversion may write
WATCH_INTERVAL_S = 0.2
PROGRAM_CACHE_S = 60.0                # program lookups are cached this long (the registry asks for every file)


class ConversionFailed(ValueError):
    """The program ran but produced nothing usable (the text has the end of its output)."""


@dataclass(frozen=True)
class Program:
    key: str
    label: str
    executables: tuple[str, ...]
    packages: dict[str, str] = field(default_factory=dict)     # apt / dnf / pacman / zypper / brew / winget
    locations: tuple[str, ...] = ()                            # usual install paths outside PATH (macOS, Windows)


PROGRAMS: dict[str, Program] = {program.key: program for program in (
    Program("libreoffice", "LibreOffice", ("soffice", "libreoffice"),
            {"apt": "libreoffice", "dnf": "libreoffice", "pacman": "libreoffice-fresh", "zypper": "libreoffice",
             "brew": "--cask libreoffice", "winget": "TheDocumentFoundation.LibreOffice"},
            ("/Applications/LibreOffice.app/Contents/MacOS/soffice", r"C:\Program Files\LibreOffice\program\soffice.exe")),
    Program("calibre", "Calibre (ebook-convert)", ("ebook-convert",),
            {"apt": "calibre", "dnf": "calibre", "pacman": "calibre", "zypper": "calibre", "brew": "--cask calibre",
             "winget": "calibre.calibre"},
            ("/Applications/calibre.app/Contents/MacOS/ebook-convert", "/opt/calibre/ebook-convert",
             r"C:\Program Files\Calibre2\ebook-convert.exe")),
    Program("mupdf", "MuPDF (mutool)", ("mutool",),
            {"apt": "mupdf-tools", "dnf": "mupdf", "pacman": "mupdf-tools", "zypper": "mupdf", "brew": "mupdf-tools"}),
    Program("djvulibre", "DjVuLibre (djvutxt)", ("djvutxt",),
            {"apt": "djvulibre-bin", "dnf": "djvulibre", "pacman": "djvulibre", "zypper": "djvulibre", "brew": "djvulibre"}),
    Program("readpst", "readpst (libpst)", ("readpst",),
            {"apt": "pst-utils", "dnf": "libpst", "pacman": "libpst", "zypper": "readpst", "brew": "libpst"}),
    Program("7z", "7-Zip (7z)", ("7z", "7za"),
            {"apt": "p7zip-full", "dnf": "p7zip-plugins", "pacman": "7zip", "zypper": "7zip", "brew": "p7zip",
             "winget": "7zip.7zip"}),
    Program("tesseract", "Tesseract OCR", ("tesseract",),
            {"apt": "tesseract-ocr", "dnf": "tesseract", "pacman": "tesseract", "zypper": "tesseract-ocr",
             "brew": "tesseract", "winget": "UB-Mannheim.TesseractOCR"}),
)}

_found: dict[str, tuple[float, str | None]] = {}
_warned: set[str] = set()


def find_program(key: str | Program) -> str | None:
    """Absolute path of the program (PATH first, then its usual install locations), None when missing. A Program
    not in PROGRAMS (another family's, engine/tools/code/binary_formats.py) is found the same way."""
    program = key if isinstance(key, Program) else PROGRAMS[key]
    key = program.key
    cached = _found.get(key)
    if cached and time.monotonic() - cached[0] < PROGRAM_CACHE_S:
        return cached[1]
    # the PATH, then tools.extra_program_dirs and the carlegid_tools conda environment (engine/core/platform/program_paths.py)
    path = next((found for found in (which(name) for name in program.executables) if found), None)
    if path is None:
        path = next((location for location in program.locations if os.path.isfile(location)
                     and os.access(location, os.X_OK)), None)
    _found[key] = (time.monotonic(), path)
    return path


def has_program(key: str) -> bool:
    return find_program(key) is not None


def _linux_distro() -> str:
    try:
        text = Path("/etc/os-release").read_text(encoding="utf-8")
    except OSError:
        return ""
    import re

    return " ".join(re.findall(r"^ID(?:_LIKE)?=\"?([^\"\n]+)", text, re.MULTILINE))


def install_hint(key: str | Program) -> str:
    """The command that installs the program here (CarlEgid never runs it), or an instruction."""
    program = key if isinstance(key, Program) else PROGRAMS[key]
    packages = program.packages
    if sys.platform == "darwin" and packages.get("brew"):
        return f"brew install {packages['brew']}"
    if sys.platform.startswith("win"):
        return f"winget install {packages['winget']}" if packages.get("winget") else f"install {program.label}"
    distro = _linux_distro()
    for keys, manager, command in ((("debian", "ubuntu"), "apt", "sudo apt install"),
                                   (("fedora", "rhel", "centos"), "dnf", "sudo dnf install"),
                                   (("arch",), "pacman", "sudo pacman -S"), (("suse",), "zypper", "sudo zypper install")):
        if any(word in distro for word in keys) and packages.get(manager):
            return f"{command} {packages[manager]}"
    return f"install {program.label} from your distribution's packages"


def requirement_text(keys: tuple[str, ...]) -> str:
    """'LibreOffice' or 'Calibre (ebook-convert) or MuPDF (mutool)': what a format needs, for the messages."""
    return " or ".join(PROGRAMS[key].label for key in keys)


def missing_message(keys: tuple[str, ...], extension: str) -> str:
    hints = "; ".join(f"{PROGRAMS[key].label}: {install_hint(key)}" for key in keys)
    return f"reading {extension} files needs {requirement_text(keys)}, not installed on this computer ({hints})"


def program_status() -> list[dict]:
    """Every document program and whether this computer has it (the doctor's check)."""
    return [{"key": key, "name": program.label, "available": has_program(key), "install": install_hint(key)}
            for key, program in PROGRAMS.items()]


# ---------------------------------------------------------------------------
# Running a program on an untrusted file
# ---------------------------------------------------------------------------

def conversion_timeout(path: Path) -> float:
    try:
        megabytes = path.stat().st_size / (1024 * 1024)
    except OSError:
        megabytes = 0
    return float(min(CONVERT_MAX_S, CONVERT_BASE_S + CONVERT_PER_MB_S * megabytes))


def _folder_bytes(folder: Path) -> int:
    total = 0
    for directory, _folders, files in os.walk(folder, followlinks=False):
        for name in files:
            try:
                total += os.lstat(os.path.join(directory, name)).st_size
            except OSError:
                continue
    return total


def _program_folders(executable: str) -> list[Path]:
    """
    The program's own folder when the sandbox would hide it (installed in HOME or a temporary folder). A program of a
    conda environment loads its libraries from <env>/lib (and data from <env>/share): the whole environment is bound
    read-only; elsewhere the bin folder and a sibling lib folder.
    """
    real = Path(os.path.realpath(executable)).parent
    hidden_roots = [Path(os.path.realpath(Path.home())), Path("/tmp"), Path("/var/tmp")]
    if not any(real == root or real.is_relative_to(root) for root in hidden_roots):
        return []
    for prefix in (real.parent, real.parent.parent):          # <env>/bin, <env>/Library/bin (Windows)
        if (prefix / "conda-meta").is_dir():
            return [prefix]
    from engine.core.platform.program_paths import LOCAL_OPT

    if real.name == "bin" and real.parent.parent == Path(os.path.realpath(os.path.expanduser(LOCAL_OPT))):
        return [real.parent]                                   # ~/.local/opt/<program>: its lib, share, libexec too
    library = real.parent / "lib"
    return [real, library] if real.name == "bin" and library.is_dir() and library != Path.home() / "lib" else [real]


def _kill(process: subprocess.Popen) -> None:
    from engine.core.platform.os_support import kill_tree

    try:
        kill_tree(process.pid)                              # the process group on POSIX, taskkill /T on Windows
    except (OSError, AttributeError):
        process.kill()
    process.wait()


def run_program(command: list[str], work: Path, *, timeout_s: float, readable: list[Path] | None = None,
                max_output_bytes: int = MAX_OUTPUT_BYTES, allow_snap: bool = False,
                extra_env: dict[str, str] | None = None) -> str:
    """
    Runs a reader program in the sandbox (no network, writes only in `work`), killed beyond the time or the
    output size. Returns its output (stdout + stderr); ConversionFailed on a non-zero exit, UnsafeDocument
    when the output grows beyond the limit, ConversionFailed with "timed out" after timeout_s.
    allow_snap: the program is a snap package (snap-confine cannot start inside bubblewrap): it runs under the snap's
    own confinement (AppArmor + seccomp profile of the package) with the same limits and timeout, and it is logged.
    Only callers that copy the input into `work` first pass it (graphics: GIMP).
    extra_env: variables added to the program's small fixed environment (where /usr/bin/env is missing: Windows).
    """
    from engine.sandbox.core import PROFILE_TASK, ResourceLimits, limits_prefix, sandbox_prefix

    work = Path(work).resolve()
    (work / "home").mkdir(parents=True, exist_ok=True)
    (work / "tmp").mkdir(parents=True, exist_ok=True)
    name = Path(command[0]).name
    bound = [Path(p).resolve() for p in readable or []] + _program_folders(command[0])
    prefix = sandbox_prefix(PROFILE_TASK, work, cwd=work, network=False, readable=bound)
    if allow_snap and prefix:
        prefix = []
        logger.warning("%s is a snap package: it runs under the snap's own confinement instead of bubblewrap", name)
    elif not prefix and "isolation" not in _warned:
        _warned.add("isolation")
        logger.warning("Document conversions run without file system isolation (bubblewrap is missing or cannot "
                       "create namespaces): resource limits and timeouts only")
    limits = replace(ResourceLimits.from_settings(None, timeout_s), file_size_mb=max(16, max_output_bytes // (1024 * 1024)))
    wrapper, mechanisms = limits_prefix(limits)
    environment = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
                   "HOME": str(work / "home"), "TMPDIR": str(work / "tmp")}
    if "systemd-scope" in mechanisms:
        # systemd-run reaches the user manager through these; inside bubblewrap /run/user is hidden and the bus
        # address removed, so the program itself never sees them
        environment.update({name: os.environ[name] for name in ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
                            if os.environ.get(name)})
    if os.environ.get("SYSTEMROOT"):
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]          # Windows programs need it
    if extra_env:
        environment.update(extra_env)
    started = time.monotonic()
    with tempfile.TemporaryFile(dir=work) as output:
        try:
            process = subprocess.Popen([*wrapper, *prefix, *command], cwd=work, stdin=subprocess.DEVNULL, stdout=output,
                                       stderr=subprocess.STDOUT, env=environment, start_new_session=True)
        except OSError as exc:
            raise ConversionFailed(f"{name} could not start: {exc}") from exc
        deadline = started + timeout_s
        try:
            with processes.tracked(process):        # a stopped task kills it (engine/core/platform/processes.py)
                while process.poll() is None:
                    if time.monotonic() > deadline:
                        raise ConversionFailed(f"{name} timed out after {timeout_s:.0f} seconds")
                    if _folder_bytes(work) > max_output_bytes:
                        raise UnsafeDocument(f"{name} wrote more than {max_output_bytes // (1024 * 1024)} MB: stopped")
                    time.sleep(WATCH_INTERVAL_S)
            processes.check_cancelled()
        except BaseException:
            _kill(process)
            raise
        output.seek(0)
        text = output.read().decode("utf-8", errors="replace")
    logger.info("%s ran in %.1f s (exit %s, %s)", name, time.monotonic() - started, process.returncode,
                "sandboxed" if prefix else "limits only")
    if process.returncode != 0:
        raise ConversionFailed(f"{name} failed (exit {process.returncode}): {text.strip()[-400:]}")
    return text


def _input_checked(path: Path) -> Path:
    path = Path(path).resolve()
    check_size(path, MAX_INPUT_BYTES, UnsafeDocument, "file too large to convert ({size:,} bytes)")
    return path


# ---------------------------------------------------------------------------
# LibreOffice, Calibre, MuPDF, DjVuLibre
# ---------------------------------------------------------------------------

LIBREOFFICE_PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="OOXMLRecalcMode" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Formula/Load"><prop oor:name="ODFRecalcMode" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Misc"><prop oor:name="FirstRun" oor:op="fuse"><value>false</value></prop></item>
</oor:items>
"""


def libreoffice_convert(path: Path, target: str, work: Path) -> Path:
    """The file converted by LibreOffice to `target` (odt, ods, odp, odg, pdf) inside work/out."""
    program = find_program("libreoffice")
    if program is None:
        raise FormatUnavailable(missing_message(("libreoffice",), path.suffix.lower()))
    source = _input_checked(path)
    profile = work / "lo-profile"
    (profile / "user").mkdir(parents=True, exist_ok=True)
    (profile / "user" / "registrymodifications.xcu").write_text(LIBREOFFICE_PROFILE, encoding="utf-8")
    out = work / "out"
    out.mkdir(parents=True, exist_ok=True)
    log = run_program([program, f"-env:UserInstallation={profile.as_uri()}", "--headless", "--invisible", "--norestore",
                       "--nolockcheck", "--nodefault", "--nologo", "--convert-to", target, "--outdir", str(out), str(source)],
                      work, timeout_s=conversion_timeout(source), readable=[source])
    produced = sorted(out.glob(f"*.{target}"))
    if not produced:
        raise ConversionFailed(f"LibreOffice could not convert {path.name}: {log.strip()[-300:] or 'no output'}")
    return produced[0]


def ebook_convert(path: Path, work: Path, target: str = ".epub") -> Path:
    """The e-book converted by Calibre (EPUB by default) inside work/out."""
    program = find_program("calibre")
    if program is None:
        raise FormatUnavailable(missing_message(("calibre",), path.suffix.lower()))
    source = _input_checked(path)
    out = work / "out"
    out.mkdir(parents=True, exist_ok=True)
    result = out / f"book{target}"
    log = run_program([program, str(source), str(result)], work, timeout_s=conversion_timeout(source), readable=[source])
    if not result.is_file():
        raise ConversionFailed(f"Calibre could not convert {path.name}: {log.strip()[-300:] or 'no output'}")
    return result


def mutool_pages(path: Path, work: Path, max_pages: int) -> list[str]:
    """Text of each page (MuPDF reads XPS, OXPS, EPUB, MOBI, FB2, CBZ, PDF), at most max_pages."""
    program = find_program("mupdf")
    if program is None:
        raise FormatUnavailable(missing_message(("mupdf",), path.suffix.lower()))
    source = _input_checked(path)
    out = work / "out"
    out.mkdir(parents=True, exist_ok=True)
    run_program([program, "draw", "-q", "-F", "txt", "-o", str(out / "page%d.txt"), str(source), f"1-{max(1, max_pages)}"],
                work, timeout_s=conversion_timeout(source), readable=[source])
    pages = sorted(out.glob("page*.txt"), key=lambda item: int(item.stem[4:] or 0))
    return [page.read_text(encoding="utf-8", errors="replace") for page in pages]


def djvu_pages(path: Path, work: Path) -> list[str]:
    """
    Text layer of a DjVu document, exactly one string per page ("" for a page without a text layer).

    The plain output of djvutxt cannot be used for this: it separates the pages with form feeds but writes nothing at
    all for a page without a text layer (checked with DjVuLibre 3.5.28), so every page after a blank or image-only
    page got the number of the page before it. `djvutxt -detail=page` writes one S-expression per page instead,
    `()` for a page without text (djvu_page_texts); the plain form-feed split stays as the fallback for an output
    that is not in that form.
    """
    program = find_program("djvulibre")
    if program is None:
        raise FormatUnavailable(missing_message(("djvulibre",), path.suffix.lower()))
    source = _input_checked(path)
    out = work / "out"
    out.mkdir(parents=True, exist_ok=True)
    target = out / "text.txt"
    run_program([program, "-detail=page", str(source), str(target)], work, timeout_s=conversion_timeout(source),
                readable=[source])
    data = target.read_bytes() if target.is_file() else b""
    if not data.strip():
        return []
    pages = djvu_page_texts(data)
    if pages is not None:
        return pages
    pages = data.decode("utf-8", errors="replace").split("\f")
    return pages[:-1] if len(pages) > 1 and pages[-1].strip() == "" else pages


_SEXPR_ESCAPES = {ord("n"): b"\n", ord("t"): b"\t", ord("r"): b"\r", ord("f"): b"\f", ord("b"): b"\b",
                  ord("v"): b"\v", ord("a"): b"\a"}


def _sexpr_string(data: bytes, index: int) -> tuple[str, int]:
    """The S-expression string starting after the quote at index - 1; (text, index after the closing quote)."""
    out = bytearray()
    while index < len(data):
        byte = data[index]
        if byte == 0x22:                                                   # closing "
            return out.decode("utf-8", errors="replace"), index + 1
        if byte == 0x5C and index + 1 < len(data):                         # backslash escape
            following = data[index + 1]
            digits = data[index + 1:index + 4]
            if len(digits) == 3 and all(0x30 <= d <= 0x37 for d in digits):   # \ooo: one byte (djvutxt -escape)
                out.append(int(digits, 8) & 0xFF)
                index += 4
                continue
            out += _SEXPR_ESCAPES.get(following, bytes([following]))     # \n \t ... or the character itself (\" \\)
            index += 2
            continue
        out.append(byte)
        index += 1
    raise ValueError("unterminated string")


def djvu_page_texts(data: bytes) -> list[str] | None:
    """
    The pages of `djvutxt -detail=page`: one top-level expression per page, `(page x0 y0 x1 y1 "text")` or `()` for
    a page without a text layer; the strings of an expression joined by new lines. None when data is not that form.
    """
    pages: list[str] = []
    index, depth, strings = 0, 0, []
    try:
        while index < len(data):
            byte = data[index]
            if byte == 0x22:
                if depth == 0:
                    return None
                text, index = _sexpr_string(data, index + 1)
                strings.append(text)
                continue
            if byte == 0x28:                                                   # (
                depth += 1
            elif byte == 0x29:                                                 # )
                depth -= 1
                if depth < 0:
                    return None
                if depth == 0:
                    pages.append("\n".join(strings))
                    strings = []
            elif depth == 0 and not chr(byte).isspace():
                return None                                                    # plain text, not an S-expression
            index += 1
    except ValueError:
        return None
    return pages if depth == 0 and pages else None
