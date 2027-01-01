"""
Where the symbols of a new schematic may come from: only places whose definitions can be read and checked.

  - template schematics: their embedded `lib_symbols` (full names such as "Device:R");
  - symbol libraries given by the user (.kicad_sym, e.g. the project's own): nickname = file name without extension,
    so "MyLib:Sensor" or just "Sensor" when only one given library has it;
  - KiCad's own symbol libraries when KiCad is installed (setting cad.kicad_symbols_dir, the KICAD*_SYMBOL_DIR
    environment variables, the usual install folders): "Device:R" = symbols/Device.kicad_sym, symbol R. The KiCad
    flatpak (KiCad 9+) keeps its symbols in a runtime of their own (org.kicad.KiCad.Library.Symbols), found too.

A name found nowhere is refused with the closest names that do exist: a symbol is never invented, because its pins
(numbers, positions) are what the connections are drawn to. Derived symbols (`extends`) are flattened as KiCad does
when it embeds them: the parent's drawing and pins with the child's name and properties.
"""

from __future__ import annotations

import difflib
import glob
import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.cad.kicad import KicadError, LibSymbol, UNIT_NAME, load, parse_lib_symbol
from engine.formats.cad.sexpr import Node, parse, quote
from engine.formats.common.budget import check_size

KICAD_SYMBOL_ENV = ("KICAD10_SYMBOL_DIR", "KICAD9_SYMBOL_DIR", "KICAD8_SYMBOL_DIR", "KICAD7_SYMBOL_DIR",
                    "KICAD6_SYMBOL_DIR", "KICAD_SYMBOL_DIR")
# Glob patterns allowed ("*" = the flatpak architecture folder): the user's installation first, then the system's
USUAL_SYMBOL_DIRS = (
    "/usr/share/kicad/symbols", "/usr/local/share/kicad/symbols",
    "~/.local/share/flatpak/runtime/org.kicad.KiCad.Library.Symbols/*/stable/active/files/symbols",
    "/var/lib/flatpak/runtime/org.kicad.KiCad.Library.Symbols/*/stable/active/files/symbols",
    "/var/lib/flatpak/app/org.kicad.KiCad/current/active/files/share/kicad/symbols",
    "~/.local/share/flatpak/app/org.kicad.KiCad/current/active/files/share/kicad/symbols",
    "/Applications/KiCad/KiCad.app/Contents/SharedSupport/symbols",
)
WINDOWS_ROOT = r"C:\Program Files\KiCad"
MAX_LIBRARY_BYTES = 64 * 1024 * 1024


def kicad_symbol_dirs(configured: str = "", auto_detect: bool = True) -> list[Path]:
    """KiCad's installed symbol folders (the configured one first)."""
    candidates: list[str] = []
    if configured:
        candidates.append(configured)
    if auto_detect:
        candidates += [os.environ[name] for name in KICAD_SYMBOL_ENV if os.environ.get(name)]
        for pattern in USUAL_SYMBOL_DIRS:
            expanded = os.path.expanduser(pattern)
            candidates += sorted(glob.glob(expanded)) if "*" in expanded else [expanded]
        if sys.platform.startswith("win") and os.path.isdir(WINDOWS_ROOT):
            for version in sorted(os.listdir(WINDOWS_ROOT), reverse=True):
                candidates.append(os.path.join(WINDOWS_ROOT, version, "share", "kicad", "symbols"))
    folders, seen = [], set()
    for candidate in candidates:
        folder = Path(os.path.expanduser(candidate))
        if folder.is_dir() and folder.resolve() not in seen:
            seen.add(folder.resolve())
            folders.append(folder)
    return folders


@dataclass
class Library:
    """One .kicad_sym (or the lib_symbols of a schematic): name in the file -> node."""
    label: str
    text: str
    symbols: dict[str, Node]
    version: int
    nickname: str = ""          # "" for embedded symbols (their names already carry "Lib:")


@dataclass
class ResolvedSymbol:
    lib_id: str
    text: str                   # the symbol to embed, named lib_id, flattened
    symbol: LibSymbol
    source: str
    version: int


@dataclass
class SymbolSources:
    embedded: list[Library] = field(default_factory=list)
    libraries: list[Library] = field(default_factory=list)
    kicad_dirs: list[Path] = field(default_factory=list)
    _loaded: dict[str, Library | None] = field(default_factory=dict)

    def describe(self) -> str:
        parts = [lib.label for lib in self.embedded + self.libraries]
        if self.kicad_dirs:
            parts.append("KiCad's symbol libraries in " + ", ".join(str(d) for d in self.kicad_dirs))
        return "; ".join(parts) if parts else "none"

    def kicad_library(self, nickname: str) -> Library | None:
        if nickname in self._loaded:
            return self._loaded[nickname]
        library = None
        for folder in self.kicad_dirs:
            path = folder / f"{nickname}.kicad_sym"
            # a nickname is one file name in KiCad's folders: "../x" left them (review 2026-10-29)
            if any(c in nickname for c in "/\\\0") or nickname.startswith(".") or ":" in nickname:
                break
            if path.is_file():
                library = read_library(path, nickname, f"KiCad library {nickname} ({path})")
                break
        self._loaded[nickname] = library
        return library

    def kicad_nicknames(self) -> list[str]:
        names = set()
        for folder in self.kicad_dirs:
            names.update(p.stem for p in folder.glob("*.kicad_sym"))
        return sorted(names)

    def resolve(self, lib_id: str) -> ResolvedSymbol:
        lib_id = str(lib_id or "").strip()
        if not lib_id:
            raise KicadError("a component needs \"symbol\": a library symbol such as Device:R")
        nickname, _, name = lib_id.rpartition(":")
        for library in self.embedded:
            if lib_id in library.symbols:
                return _resolved(library, lib_id, lib_id)
        own = [lib for lib in self.libraries if (not nickname and name in lib.symbols)
               or (lib.nickname == nickname and name in lib.symbols)]
        if len(own) > 1 and not nickname:
            raise KicadError(f"symbol {name} is in several libraries ({', '.join(lib.nickname for lib in own)}): "
                             f"write it as Library:{name}")
        if own:
            return _resolved(own[0], name, f"{own[0].nickname}:{name}")
        if nickname:
            library = self.kicad_library(nickname)
            if library is not None and name in library.symbols:
                return _resolved(library, name, lib_id)
        raise KicadError(self._not_found(lib_id, nickname, name))

    def _not_found(self, lib_id: str, nickname: str, name: str) -> str:
        known = [n for lib in self.embedded for n in lib.symbols]
        known += [f"{lib.nickname}:{n}" for lib in self.libraries for n in lib.symbols]
        if nickname:
            library = self.kicad_library(nickname)
            if library is not None:
                known += [f"{nickname}:{n}" for n in library.symbols]
        close = difflib.get_close_matches(lib_id, known, n=5, cutoff=0.5)
        if not close and not nickname:
            close = [k for k in known if k.split(":")[-1].lower() == name.lower()][:5]
        hint = f" Did you mean {', '.join(close)}?" if close else ""
        where = self.describe()
        missing_lib = ""
        if nickname and self.kicad_dirs and self.kicad_library(nickname) is None:
            nicknames = difflib.get_close_matches(nickname, self.kicad_nicknames(), n=3, cutoff=0.5)
            missing_lib = f" KiCad has no library {nickname}" + (f" (close: {', '.join(nicknames)})" if nicknames else "") + "."
        if not self.kicad_dirs:
            missing_lib += (" KiCad's symbol libraries are not on this computer (setting cad.kicad_symbols_dir): give "
                            "a template schematic or a .kicad_sym library that contains the symbol.")
        return (f"symbol {lib_id} is not verifiable: it is not in the available symbol sources ({where}).{hint}"
                f"{missing_lib} Symbols are never invented: their pins are what the connections are drawn to.")


def read_library(path: Path, nickname: str, label: str) -> Library:
    check_size(path, MAX_LIBRARY_BYTES, KicadError, "{name}: symbol library too large to read")
    doc = load(path, MAX_LIBRARY_BYTES)
    if doc.kind != "symbol_lib" or doc.root is None:
        raise KicadError(f"{path.name} is not a KiCad 6+ symbol library (.kicad_sym)")
    return Library(label, doc.text, {node.atom(0): node for node in doc.root.children("symbol")}, doc.version, nickname)


def embedded_library(path: Path) -> Library:
    """The lib_symbols of a schematic, usable as symbol source."""
    doc = load(path)
    if doc.kind != "schematic" or doc.root is None:
        raise KicadError(f"{path.name} is not a KiCad 6+ schematic (.kicad_sch): it cannot be a template")
    libs = doc.root.child("lib_symbols")
    symbols = {node.atom(0): node for node in libs.children("symbol")} if libs is not None else {}
    return Library(f"template schematic {path.name}", doc.text, symbols, doc.version)


def _renamed(text: str, node: Node, new_name: str) -> str:
    """The source of node with its name atom (the first one) replaced."""
    name_atom = node.items[1]
    source = text[node.start:node.end]
    offset = node.start
    return source[:name_atom.start - offset] + quote(new_name) + source[name_atom.end - offset:]


def _flatten(library: Library, name: str, lib_id: str, depth: int = 0) -> str:
    node = library.symbols[name]
    parent_name = node.value("extends")
    if not parent_name:
        return _renamed(library.text, node, lib_id)
    if depth > 8 or parent_name not in library.symbols:
        raise KicadError(f"symbol {name} extends {parent_name}, which is not in {library.label}")
    parent_text = _flatten(library, parent_name, parent_name, depth + 1)       # the parent, itself flattened
    parent = parse(parent_text)
    pieces = []
    short = lib_id.split(":")[-1]
    for item in parent.items[2:]:
        source = parent_text[item.start:item.end]
        if isinstance(item, Node) and item.head == "property":
            continue
        if isinstance(item, Node) and item.head == "symbol":
            sub_name = item.atom(0)
            match = UNIT_NAME.search(sub_name)
            if match:
                source = _renamed(parent_text, item, short + match.group(0))
        pieces.append(source)
    child_props = [library.text[item.start:item.end] for item in node.children("property")]
    return f"(symbol {quote(lib_id)} " + "\n".join(child_props + pieces) + ")"


def _resolved(library: Library, name: str, lib_id: str) -> ResolvedSymbol:
    text = _flatten(library, name, lib_id)
    symbol = parse_lib_symbol(parse(text))
    if not symbol.pins:
        raise KicadError(f"symbol {lib_id} has no pins: nothing to connect")
    return ResolvedSymbol(lib_id, text, symbol, library.label, library.version)


def sources_from(template: Path | None, libraries: list[Path], settings) -> SymbolSources:
    sources = SymbolSources()
    if template is not None:
        sources.embedded.append(embedded_library(template))
    for path in libraries:
        nickname = re.sub(r"\s+", "_", path.stem)
        sources.libraries.append(read_library(path, nickname, f"library {path.name}"))
    sources.kicad_dirs = kicad_symbol_dirs(getattr(settings, "kicad_symbols_dir", "") or "",
                                           bool(getattr(settings, "auto_detect_kicad", True)))
    return sources
