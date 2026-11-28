"""
Fritzing part definitions (.fzp) and the local parts library.

A part definition names the module (moduleId), its title and properties, the connectors (id, name, description),
the buses (connectors joined inside the part: the strips of a breadboard, the GND pins of a board) and the SVG of each
view with its layers. A sketch (.fzz) bundles the definitions of its CUSTOM parts only: the core parts live in
Fritzing's library (the fritzing-parts folder), which CarlEgid reads when it is on this computer (setting
fritzing.parts_dir, else the usual install folders). Without it the pin names, the buses and the unconnected pins of
the core parts stay unknown, and create_fritzing cannot verify their module ids.
"""

from __future__ import annotations

import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

from engine.formats.fritzing.xmlsafe import FritzingError, Node, parse

VIEW_TAGS = {"breadboardView": "breadboard", "schematicView": "schematic", "pcbView": "pcb"}
VIEW_ELEMENT = {view: tag for tag, view in VIEW_TAGS.items()}
VIEWS = ("breadboard", "schematic", "pcb")
MAX_FZP_BYTES = 4 * 1024 * 1024
MAX_LIBRARY_FILES = 30_000
LIBRARY_FOLDERS = ("core", "contrib", "user", "obsolete")
MODULE_ID = re.compile(rb"<module\b[^>]*?\bmoduleId\s*=\s*[\"']([^\"']+)[\"']", re.IGNORECASE)
TITLE = re.compile(rb"<title>([^<]{1,200})</title>")

# Usual places of the parts library: package installs, the official tarball/AppImage folder, Flatpak, macOS,
# Windows, and the user's own parts folder (Documents/Fritzing/parts, where Fritzing keeps imported parts)
COMMON_PARTS_DIRS = (
    "/usr/share/fritzing/fritzing-parts", "/usr/share/fritzing-parts", "/usr/share/fritzing/parts",
    "/usr/local/share/fritzing/fritzing-parts", "/usr/local/share/fritzing-parts", "/opt/fritzing/fritzing-parts",
    "/opt/Fritzing/fritzing-parts", "~/fritzing-parts", "~/.local/share/fritzing/fritzing-parts",
    "~/.local/share/fritzing-parts", "/var/lib/flatpak/app/org.fritzing.Fritzing/current/active/files/share/fritzing/fritzing-parts",
    "~/.local/share/flatpak/app/org.fritzing.Fritzing/current/active/files/share/fritzing/fritzing-parts",
    "/Applications/Fritzing.app/Contents/MacOS/fritzing-parts", "/Applications/Fritzing.app/Contents/Resources/fritzing-parts",
    "C:/Program Files/Fritzing/fritzing-parts", "C:/Program Files (x86)/Fritzing/fritzing-parts",
    "~/Documents/Fritzing/parts", "~/Fritzing/parts",
)


@dataclass
class ConnectorDef:
    id: str
    name: str = ""
    description: str = ""
    type: str = ""


@dataclass
class PartDef:
    module_id: str
    title: str = ""
    label: str = ""
    version: str = ""
    author: str = ""
    description: str = ""
    fritzing_version: str = ""
    properties: dict[str, str] = field(default_factory=dict)
    connectors: dict[str, ConnectorDef] = field(default_factory=dict)
    buses: list[list[str]] = field(default_factory=list)
    views: dict[str, dict] = field(default_factory=dict)       # view -> {"image": str, "layers": [layer ids]}
    source: str = ""                                            # where it was read: "bundled x.fzp", a path...

    def connector(self, text: str) -> ConnectorDef | None:
        """A connector by id, else by name (case-insensitive)."""
        if text in self.connectors:
            return self.connectors[text]
        lowered = text.strip().lower()
        matches = [c for c in self.connectors.values() if c.name.strip().lower() == lowered]
        return matches[0] if len(matches) == 1 else None

    def layer(self, view: str) -> str:
        """The main layer of the part in a view (pcb: copper0 for through-hole parts, else the first one)."""
        layers = self.views.get(view, {}).get("layers") or []
        if view == "pcb" and "copper0" in layers:
            return "copper0"
        return layers[0] if layers else DEFAULT_LAYER[view]


DEFAULT_LAYER = {"breadboard": "breadboard", "schematic": "schematic", "pcb": "copper0"}


def _view_name(tag: str) -> str:
    return VIEW_TAGS.get(tag, tag[:-4] if tag.endswith("View") else tag)


def parse_fzp(data: bytes, source: str = "") -> PartDef:
    if len(data) > MAX_FZP_BYTES:
        raise FritzingError(f"part definition too large ({len(data):,} bytes)")
    root = parse(data, "part definition")
    if root.tag != "module" or not root.attrs.get("moduleId"):
        raise FritzingError("not a Fritzing part definition (no <module moduleId=...>)")
    part = PartDef(root.attrs["moduleId"], title=root.child_text("title"), label=root.child_text("label"),
                   version=root.child_text("version"), author=root.child_text("author"),
                   description=re.sub(r"<[^>]+>", " ", root.child_text("description")).strip(),
                   fritzing_version=root.attrs.get("fritzingVersion", ""), source=source)
    properties = root.child("properties")
    for prop in properties.all("property") if properties is not None else []:
        name = prop.attrs.get("name", "").strip()
        if name:
            part.properties[name] = (prop.attrs.get("value") or prop.text).strip()
    views = root.child("views")
    for view in views.children if views is not None else []:
        layers = view.child("layers")
        if layers is None:
            continue
        part.views[_view_name(view.tag)] = {"image": layers.attrs.get("image", ""),
                                            "layers": [layer.attrs.get("layerId", "") for layer in layers.all("layer")]}
    connectors = root.child("connectors")
    for connector in connectors.all("connector") if connectors is not None else []:
        cid = connector.attrs.get("id", "")
        if cid:
            part.connectors[cid] = ConnectorDef(cid, connector.attrs.get("name", ""),
                                                connector.child_text("description"), connector.attrs.get("type", ""))
    buses = root.child("buses")
    for bus in buses.all("bus") if buses is not None else []:
        members = [m.attrs.get("connectorId", "") for m in bus.all("nodeMember") if m.attrs.get("connectorId")]
        if len(members) > 1:
            part.buses.append(members)
    return part


# --------------------------------------------------------------------------- #
# The local parts library
# --------------------------------------------------------------------------- #

def _is_parts_dir(folder: Path) -> bool:
    try:
        return folder.is_dir() and (any((folder / sub).is_dir() for sub in LIBRARY_FOLDERS)
                                    or any(folder.glob("*.fzp")))
    except OSError:
        return False


def parts_dirs(setting: str = "", auto_detect: bool = True) -> list[Path]:
    """The parts folders to use: the configured ones (separated by os.pathsep), else the usual install folders found."""
    configured = [Path(os.path.expanduser(p.strip())) for p in str(setting or "").split(os.pathsep) if p.strip()]
    if configured:
        return [p for p in configured if _is_parts_dir(p)]
    if not auto_detect:
        return []
    found = []
    for raw in COMMON_PARTS_DIRS:
        folder = Path(os.path.expanduser(raw))
        if _is_parts_dir(folder) and folder not in found:
            found.append(folder)
    return found


@dataclass
class Library:
    folders: list[Path] = field(default_factory=list)
    files: dict[str, Path] = field(default_factory=dict)        # moduleId -> .fzp
    titles: dict[str, str] = field(default_factory=dict)        # moduleId -> title
    truncated: bool = False
    _defs: dict[str, PartDef | None] = field(default_factory=dict)

    def get(self, module_id: str) -> PartDef | None:
        if module_id not in self._defs:
            path = self.files.get(module_id)
            definition = None
            if path is not None:
                try:
                    definition = parse_fzp(path.read_bytes(), str(path))
                except (OSError, FritzingError):
                    definition = None
            self._defs[module_id] = definition
        return self._defs[module_id]


_CACHE: dict[tuple, Library] = {}
_CACHE_LOCK = threading.Lock()
MAX_CACHED_LIBRARIES = 4                  # a new entry whenever a parts folder changes: the oldest ones are dropped


def _library_files(folder: Path):
    yield from sorted(folder.glob("*.fzp"))
    for sub in LIBRARY_FOLDERS:
        if (folder / sub).is_dir():
            yield from sorted((folder / sub).glob("*.fzp"))


def load_library(folders: list[Path]) -> Library:
    """The moduleId index of the parts folders (only the head of each .fzp is read; cached until a folder changes)."""
    key = tuple((str(f), _mtime(f)) for f in folders)
    with _CACHE_LOCK:
        if key in _CACHE:
            return _CACHE[key]
    library = Library(list(folders))
    count = 0
    for folder in folders:
        for path in _library_files(folder):
            count += 1
            if count > MAX_LIBRARY_FILES:
                library.truncated = True
                break
            try:
                with path.open("rb") as handle:
                    head = handle.read(8192)
            except OSError:
                continue
            match = MODULE_ID.search(head)
            if match:
                module = match.group(1).decode("utf-8", "replace")
                library.files.setdefault(module, path)
                title = TITLE.search(head)
                if title:
                    library.titles.setdefault(module, title.group(1).decode("utf-8", "replace").strip())
    with _CACHE_LOCK:
        _CACHE[key] = library
        while len(_CACHE) > MAX_CACHED_LIBRARIES:
            _CACHE.pop(next(iter(_CACHE)))
    return library


def _mtime(folder: Path) -> float:
    try:
        return max([folder.stat().st_mtime] + [(folder / s).stat().st_mtime for s in LIBRARY_FOLDERS if (folder / s).is_dir()])
    except OSError:
        return 0.0


def library_from_settings(settings) -> Library:
    """The library named by the fritzing settings (an empty one when no parts folder is found)."""
    folders = parts_dirs(getattr(settings, "parts_dir", ""), bool(getattr(settings, "auto_detect_parts", True)))
    return load_library(folders) if folders else Library()


def element_view(node: Node) -> str:
    return _view_name(node.tag)
