"""
The libraries a react artifact may import, all vendored (vendored.py) and loaded offline as plain <script> files that
set a global; the page's `require` maps each module name to its global (assets/react.js).

  LIBRARIES          module name -> Library(vendored files in load order, global, prelude)
  resolve(module)    the Library of an importable module ("lodash/debounce" and "d3-scale" included), else None
  vendored_for(mods) the vendored files the given modules need, in load order, each once (React and ReactDOM first)
  globals_for(mods)  {module: global expression} for the page's require ("_.debounce" for "lodash/debounce")
  name_problems(code)  named imports a library does not export ({ Camra } from "lucide-react"), with near names

CarlEgid's own UI components ("@/components/ui/<name>", "@/lib/utils", react_ui.py) resolve here too: no vendored
file, their global under window.CarlEgidUI. A version ships only the libraries its component imports, so a page that
imports nothing loads React alone.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from engine.assistant.artifacts.kinds import react_ui, vendored


@dataclass(frozen=True)
class Library:
    files: tuple[str, ...]          # vendored names (vendored.FILES keys), in load order
    global_name: str                # what the bundle sets on window
    prelude: str = ""               # an inline script run just before the files (a global the bundle expects)


BASE = ("react", "react-dom")
LIBRARIES: dict[str, Library] = {
    "react": Library((), "React"),
    "react-dom": Library((), "ReactDOM"),
    "react-dom/client": Library((), "ReactDOM"),
    "lucide-react": Library(("lucide-react",), "LucideReact", "window.react = window.React;"),
    "recharts": Library(("react-is", "recharts"), "Recharts"),
    "lodash": Library(("lodash",), "_"),
    "papaparse": Library(("papaparse",), "Papa"),
    "xlsx": Library(("xlsx",), "XLSX"),
    "d3": Library(("d3",), "d3"),
    "mathjs": Library(("mathjs",), "math"),
}
# d3's own packages, all inside the d3 bundle
D3_PACKAGES = frozenset(f"d3-{name}" for name in (
    "array", "axis", "brush", "chord", "color", "contour", "delaunay", "dispatch", "drag", "dsv", "ease", "fetch",
    "force", "format", "geo", "hierarchy", "interpolate", "path", "polygon", "quadtree", "random", "scale",
    "scale-chromatic", "selection", "shape", "time", "time-format", "timer", "transition", "zoom"))
LODASH_PATH = re.compile(r"^lodash/([A-Za-z_$][\w$]*)(?:\.js)?$")
_NAMED = re.compile(r"""^\s*import\s+(?:type\s+)?(?:[\w$]+\s*,\s*)?\{([^}]*)\}\s*from\s*["']([^"']+)["']""", re.M)
_COMMENTS = re.compile(r"/\*.*?\*/|(?<![:\"'\w])//[^\n]*", re.S)


def available() -> list[str]:
    """The importable module names, for messages (short)."""
    return [name for name in LIBRARIES if name != "react-dom/client"] + [react_ui.PREFIX + "<name>", react_ui.UTILS]


def _base(module: str) -> str | None:
    if module in LIBRARIES:
        return module
    if module in D3_PACKAGES:
        return "d3"
    return "lodash" if LODASH_PATH.match(module) else None


def resolve(module: str) -> Library | None:
    found = _base(module)
    if found:
        return LIBRARIES[found]
    return Library((), react_ui.global_of(module)) if react_ui.known(module) else None


def vendored_for(modules: list[str]) -> list[str]:
    names = list(BASE)
    for module in modules:
        library = resolve(module)
        for name in library.files if library else ():
            if name not in names:
                names.append(name)
    return names


def preludes_for(modules: list[str]) -> dict[str, str]:
    """{vendored name: inline script to run just before it}."""
    found = {}
    for module in modules:
        library = resolve(module)
        if library and library.prelude and library.files:
            found[library.files[-1]] = library.prelude
    return found


def globals_for(modules: list[str]) -> dict[str, str]:
    mapping = {name: LIBRARIES[name].global_name for name in ("react", "react-dom", "react-dom/client")}
    for module in modules:
        base = _base(module)
        if base is None:
            if react_ui.known(module):
                mapping[module] = react_ui.global_of(module)
            continue
        lodash = LODASH_PATH.match(module)
        mapping[module] = f"_.{lodash.group(1)}" if lodash else LIBRARIES[base].global_name
    return mapping


def _accepted(library: str, name: str, names: frozenset[str]) -> bool:
    if name in names:
        return True
    if library == "ui":
        return react_ui.accepted(name, names)
    if library == "lucide-react":                 # Camera, CameraIcon and LucideCamera are the same icon
        bare = name.removeprefix("Lucide").removesuffix("Icon")
        return bare in names or name in ("Icon", "LucideIcon", "LucideProps", "IconNode")
    return False


def name_problems(code: str, path: str) -> list[str]:
    """`{ X } from "lib"` where lib does not export X (types and `type X` entries are not checked)."""
    problems = []
    for match in _NAMED.finditer(_COMMENTS.sub(" ", code)):
        base = _base(match.group(2))
        names = vendored.exported(base) if base and base not in BASE else frozenset()
        if base is None and react_ui.known(match.group(2)):
            base, names = "ui", react_ui.exports(match.group(2))
        if not names or match.group(2).startswith("lodash/"):
            continue
        for item in match.group(1).split(","):
            name = item.strip().split(" as ")[0].strip()
            if not name or name.startswith("type ") or _accepted(base, name, names):
                continue
            close = [react_ui.SAME[name]] if base == "ui" and react_ui.SAME.get(name) in names else \
                difflib.get_close_matches(name, sorted(names), n=3, cutoff=0.6)
            hint = f" (did you mean {', '.join(close)}?)" if close else ""
            problems.append(f'{path}: "{match.group(2)}" has no export {name}{hint}')
    return problems
