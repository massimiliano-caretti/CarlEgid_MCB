"""Which KiCad file this is (version, kind) and loading its S-expression."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from engine.formats.cad.sexpr import Node, SexprError, parse

from engine.formats.cad.kicad.symbols import _whole

KICAD_SUFFIXES = (".kicad_sch", ".kicad_pcb", ".kicad_pro", ".kicad_sym", ".kicad_mod")
LEGACY_SUFFIXES = (".sch", ".lib")            # recognised only by their EESchema header
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_SEGMENT_CHECKS = 30_000_000               # wire x point checks for connections in the middle of wires

# (first version date, KiCad release) per file kind: the newest entry not after the file's date names the release
KICAD_VERSIONS = {
    "schematic": ((20200310, "6 (development)"), (20211123, "6"), (20230121, "7"), (20231120, "8"), (20250114, "9")),
    "pcb": ((20171130, "5"), (20200000, "6 (development)"), (20211014, "6"), (20221018, "7"), (20240108, "8"),
            (20241229, "9")),
    "symbol_lib": ((20200000, "6 (development)"), (20211014, "6"), (20220914, "7"), (20231120, "8"), (20241209, "9")),
    "footprint": ((20171130, "5"), (20211014, "6"), (20221018, "7"), (20240108, "8"), (20241229, "9")),
}
KIND_LABELS = {"schematic": "KiCad schematic", "pcb": "KiCad board (PCB)", "symbol_lib": "KiCad symbol library",
               "footprint": "KiCad footprint", "project": "KiCad project", "legacy_schematic": "KiCad legacy schematic",
               "legacy_symbol_lib": "KiCad legacy symbol library"}
ROOT_HEADS = {"kicad_sch": "schematic", "kicad_pcb": "pcb", "kicad_symbol_lib": "symbol_lib", "footprint": "footprint",
              "module": "footprint"}


class KicadError(ValueError):
    """The file is not a readable KiCad file (the message says why)."""


# --------------------------------------------------------------------------- #
# Detection and loading
# --------------------------------------------------------------------------- #

def _head_bytes(path: Path, size: int = 256) -> bytes:
    try:
        with open(path, "rb") as handle:
            return handle.read(size)
    except OSError:
        return b""


def detect(path: Path) -> str | None:
    """The kind of KiCad file (KIND_LABELS keys), None for other files."""
    suffix = path.suffix.lower()
    if suffix == ".kicad_pro":
        return "project"
    if suffix in KICAD_SUFFIXES:
        return {".kicad_sch": "schematic", ".kicad_pcb": "pcb", ".kicad_sym": "symbol_lib",
                ".kicad_mod": "footprint"}[suffix]
    if suffix in LEGACY_SUFFIXES:
        head = _head_bytes(path).lstrip()
        if head.startswith(b"EESchema Schematic File"):
            return "legacy_schematic"
        if head.startswith(b"EESchema-LIBRARY"):
            return "legacy_symbol_lib"
        if head.startswith(b"(kicad_sch"):               # an S-expression schematic saved with an old extension
            return "schematic"
    return None


def is_kicad_file(path: Path) -> bool:
    return detect(Path(path)) is not None


def read_text(path: Path, max_bytes: int = MAX_FILE_BYTES) -> str:
    size = path.stat().st_size
    if size > max_bytes:
        raise KicadError(f"{path.name} is {size / 1e6:.1f} MB: larger than the {max_bytes / 1e6:.0f} MB read limit "
                         "(setting cad.max_file_mb)")
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")                     # KiCad 4-5 files may be in a local code page


@dataclass
class KicadDoc:
    kind: str
    path: Path
    text: str
    root: Node | None
    version: int = 0
    generator: str = ""

    @property
    def release(self) -> str:
        return release_of(self.kind, self.version)


def release_of(kind: str, version: int) -> str:
    table = KICAD_VERSIONS.get(kind)
    if not table or not version:
        return "unknown version" if kind in KICAD_VERSIONS else ""
    if version < table[0][0]:
        return f"older than KiCad {table[0][1]} (version {version})"
    name = next((label for date, label in reversed(table) if version >= date), table[0][1])
    newest = table[-1][0]
    if version > newest and version - newest > 300:        # a date well after the newest format known here
        return f"newer than KiCad {table[-1][1]} (version {version}): read best-effort"
    return f"KiCad {name}"


def load(path: Path, max_bytes: int = MAX_FILE_BYTES) -> KicadDoc:
    """The parsed file (S-expression tree, or JSON / legacy text kept as text)."""
    path = Path(path)
    kind = detect(path)
    if kind is None:
        raise KicadError(f"{path.name} is not a KiCad file")
    text = read_text(path, max_bytes)
    if kind in ("project", "legacy_schematic", "legacy_symbol_lib"):
        return KicadDoc(kind, path, text, None)
    stripped = text.lstrip()
    if kind == "schematic" and stripped.startswith("EESchema"):
        return KicadDoc("legacy_schematic", path, text, None)
    try:
        root = parse(text)
    except SexprError as exc:
        raise KicadError(f"{path.name}: not a well-formed KiCad S-expression file ({exc})") from exc
    found = ROOT_HEADS.get(root.head)
    if found is None:
        raise KicadError(f"{path.name}: unexpected top-level '{root.head}' (not a KiCad {KIND_LABELS[kind]} file)")
    number = _whole(root.value("version"), 0)
    return KicadDoc(found, path, text, root, number, root.value("generator"))


def glob_escape(text: str) -> str:
    return re.sub(r"([\[\]*?])", r"[\1]", text)
