"""
The libraries a react artifact may import, all vendored (vendored.py) and loaded offline as plain <script> files that
set a global; the page's `require` maps each module name to its global (assets/react.js).

  LIBRARIES          module name -> Library(vendored files in load order, global, prelude, postlude, style)
  ALIASES            other names of one of them ("chart.js/auto", "motion/react", OrbitControls' three paths)
  resolve(module)    the Library of an importable module ("lodash/debounce" and "d3-scale" included), else None
  vendored_for(mods) the vendored files the given modules need, in load order, each once (React and ReactDOM first)
  postludes_for(mods), styles_for(mods)   the inline scripts run after a library, the style sheets it brings
  globals_for(mods)  {module: global expression} for the page's require ("_.debounce" for "lodash/debounce")
  name_problems(code)  named imports a library does not export ({ Camra } from "lucide-react"), with near names
  instead(module)    what to write instead of a module models often reach for with these (zod: FormField's rules)

CarlEgid's own UI components ("@/components/ui/<name>", "@/lib/utils", react_ui.py) resolve here too: their global
under window.CarlEgidUI, with the vendored libraries a few of them build on (react_ui.VENDORED: the calendar on
react-day-picker, cn on clsx and tailwind-merge...). A version ships only the libraries its component imports, so a
page that imports nothing loads React alone.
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
    postlude: str = ""              # an inline script run just after them (what the browser build leaves out)
    style: str = ""                 # a vendored style sheet the import brings into the page (vendored.FILES key)


BASE = ("react", "react-dom")
ORBIT = "three/addons/controls/OrbitControls.js"
# Chart.js's browser build registers everything but leaves out the three namespaces its module exports: added, so
# `Chart.register(...registerables)` works as written (registering again changes nothing)
CHART_POSTLUDE = (
    "(function(C){if(!C||C.registerables)return;"
    "C.plugins={Colors:C.Colors,Decimation:C.Decimation,Filler:C.Filler,Legend:C.Legend,SubTitle:C.SubTitle,"
    "Title:C.Title,Tooltip:C.Tooltip};"
    "C.scales={CategoryScale:C.CategoryScale,LinearScale:C.LinearScale,LogarithmicScale:C.LogarithmicScale,"
    "RadialLinearScale:C.RadialLinearScale,TimeScale:C.TimeScale,TimeSeriesScale:C.TimeSeriesScale};"
    "C.registerables=[C.controllers,C.elements,C.plugins,C.scales];})(window.Chart);")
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
    # 2026-12-16 (VENDOR.md "AP-5")
    "three": Library(("three",), "THREE"),
    ORBIT: Library(("three", "three-orbit-controls"), "ThreeOrbitControls"),
    "chart.js": Library(("chart.js",), "Chart", postlude=CHART_POSTLUDE),
    "framer-motion": Library(("framer-motion",), "Motion"),
    "clsx": Library(("clsx",), "clsx"),
    "tailwind-merge": Library(("tailwind-merge",), "tailwindMerge"),
    "class-variance-authority": Library(("clsx", "class-variance-authority"), "classVarianceAuthority"),
    "date-fns": Library(("date-fns",), "dateFns"),
    "react-day-picker": Library(("date-fns", "react-day-picker"), "ReactDayPicker"),
    # a style sheet import gives the component nothing: require returns a global that is always there
    "react-day-picker/style.css": Library((), "Object", style="react-day-picker-css"),
    "sonner": Library(("sonner",), "Sonner"),
    "embla-carousel-react": Library(("embla-carousel-react",), "EmblaCarouselReact"),
    "cmdk": Library(("cmdk",), "Cmdk"),
    "react-hook-form": Library(("react-hook-form",), "ReactHookForm"),
    "vaul": Library(("vaul",), "Vaul"),
    "input-otp": Library(("input-otp",), "InputOTP"),
    "react-resizable-panels": Library(("react-resizable-panels",), "ReactResizablePanels"),
}
ALIASES = {"chart.js/auto": "chart.js", "motion/react": "framer-motion",
           **{f"three/{folder}/controls/OrbitControls{end}": ORBIT
              for folder in ("addons", "examples/jsm") for end in ("", ".js")}}
# d3's own packages, all inside the d3 bundle
D3_PACKAGES = frozenset(f"d3-{name}" for name in (
    "array", "axis", "brush", "chord", "color", "contour", "delaunay", "dispatch", "drag", "dsv", "ease", "fetch",
    "force", "format", "geo", "hierarchy", "interpolate", "path", "polygon", "quadtree", "random", "scale",
    "scale-chromatic", "selection", "shape", "time", "time-format", "timer", "transition", "zoom"))
# what to write instead of a module models often import with these (the refusal says it)
INSTEAD = {"zod": "validate with FormField rules={{ required: \"...\", pattern: {...} }} (react-hook-form)",
           "@hookform/resolvers": "validate with FormField rules={{ required: \"...\", pattern: {...} }} "
                                  "(react-hook-form)"}
LODASH_PATH = re.compile(r"^lodash/([A-Za-z_$][\w$]*)(?:\.js)?$")
_NAMED = re.compile(r"""^\s*import\s+(?:type\s+)?(?:[\w$]+\s*,\s*)?\{([^}]*)\}\s*from\s*["']([^"']+)["']""", re.M)
_COMMENTS = re.compile(r"/\*.*?\*/|(?<![:\"'\w])//[^\n]*", re.S)


def available() -> list[str]:
    """The importable module names, for messages (short)."""
    return [name for name in LIBRARIES if name != "react-dom/client"] + [react_ui.PREFIX + "<name>", react_ui.UTILS]


def instead(module: str) -> str:
    """" (<what to write instead>)" for a module INSTEAD names ("@hookform/resolvers/zod" included), else ""."""
    for name, hint in INSTEAD.items():
        if module == name or module.startswith(name + "/"):
            return f" ({hint})"
    return ""


def _base(module: str) -> str | None:
    if module in LIBRARIES:
        return module
    if module in ALIASES:
        return ALIASES[module]
    if module in D3_PACKAGES:
        return "d3"
    return "lodash" if LODASH_PATH.match(module) else None


def resolve(module: str) -> Library | None:
    found = _base(module)
    if found:
        return LIBRARIES[found]
    return Library(react_ui.libraries_of(module), react_ui.global_of(module)) if react_ui.known(module) else None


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


def postludes_for(modules: list[str]) -> dict[str, str]:
    """{vendored name: inline script to run just after it}."""
    found = {}
    for module in modules:
        library = resolve(module)
        if library and library.postlude and library.files:
            found[library.files[-1]] = library.postlude
    return found


def styles_for(modules: list[str]) -> str:
    """The vendored style sheets the modules bring, each once."""
    names = dict.fromkeys(library.style for library in map(resolve, modules) if library and library.style)
    return "".join(vendored.style(name) for name in names)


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
