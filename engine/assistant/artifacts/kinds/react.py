"""
The react kind: a JSX / TSX component (App.jsx, App.tsx, App.js or App.ts) whose default export is a React
component, shown as a page, like a React artifact. It may import other files of the artifact by relative path
("./components/Chart", "./styles.css": react_modules.py), each compiled like the entry. Works offline: React 18, ReactDOM, Babel and the libraries a
component may import (react_libs.py: lucide-react, recharts, lodash, papaparse, xlsx, d3, mathjs, three, chart.js,
framer-motion, react-hook-form...) are vendored (vendored.py) and shipped as files of the version; a version ships
only the libraries its component imports, and of lucide-react only the icons it imports by name (react_icons.py:
_build/lucide.<sha>.js, a few KB instead of 579). CarlEgid's own UI components (react_ui.py: "@/components/ui/button"...
with shadcn/ui's names) ship the same way, as _build/ui.<sha>.js and their CSS in the page, only those imported.

  publish     the component is compiled once on the server (react_compile.py: the vendored Babel in Node.js, in the
              sandbox) into _build/app.<sha>.js; a syntax error refuses the publish with its line. Without Node.js the
              page compiles it in the browser with the vendored Babel (3 MB more per page, as before)
  the page    loads _vendor/react, _vendor/react-dom, the imported libraries, then the compiled component (or Babel),
              then assets/react.js runs it with `require` mapping each module to its global (the JSON island's
              "modules") and mounts the default export (or a component named App) under an error boundary.
              Tailwind-style class names get their CSS written at publish (tailwind.py). Syntax, load and render
              errors are shown in the page and thrown again so the page's error handler sees them.
  validate    exactly one entry file; every import is one of the vendored modules, of the UI components or a file of
              the artifact (anything else is refused with its name and the list, a misspelt component with the near
              names); named imports a library or a component does not export; a default export or a component named
              App in the entry; the syntax of every file reached (when Node.js is here, one run for all)
  EXPORTS     jsx (the component as written), html (one standalone page with the libraries inlined)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import cache
from html import escape

from engine.assistant.artifacts.kinds import (kind_code, page_text, react_compile, react_icons, react_libs,
                                              react_modules, react_ui, tailwind, vendored)
from engine.assistant.artifacts.kinds.base import (Files, Kind, Source, asset, kept_sources, size_problems,
                                                   text_export, text_of)
from engine.assistant.artifacts.kinds.theme import json_island

ENTRY = "App.jsx"
ENTRIES = ("App.jsx", "App.tsx", "App.js", "App.ts")
MODULES = tuple(react_libs.LIBRARIES)
LIBRARIES = ("react", "react-dom", "babel")          # what a page that imports nothing loads without Node.js

_START = react_modules.START
_DEFAULT = re.compile(_START + r"export\s+default\b|" + _START + r"export\s*\{[^}]*\bas\s+default\b", re.M)
_APP = re.compile(_START + r"(?:export\s+)?(?:function\s+App\b|(?:const|let|var|class)\s+App\b)", re.M)

REACT_CSS = """#root { min-height: 100vh; }
.carlegid-error { position: fixed; inset: auto 12px 12px 12px; max-height: 60vh; overflow: auto; z-index: 2147483647;
  margin: 0; padding: .9em 1em; border-radius: 8px; border: 1px solid var(--s8); background: var(--surface);
  color: var(--ink); font: 13px/1.45 ui-monospace, Menlo, Consolas, monospace; white-space: pre-wrap; }
.carlegid-error[hidden] { display: none; }
.carlegid-error strong { color: var(--s8); }
"""


def entry_of(source: Source) -> str | None:
    """The component file: the first of ENTRIES that is there."""
    return next((path for path in ENTRIES if path in source), None)


imported_modules = react_modules.imported_modules


def validate(source: Source) -> list[str]:
    present = [path for path in ENTRIES if path in source]
    if not present:
        return [f"a react artifact needs {ENTRY} (one component file, its default export the component; "
                f"or App.tsx)"] + size_problems(source)
    problems = [f"give only one component file, not {', '.join(present)}"] if len(present) > 1 else []
    found = react_modules.graph(source, present[0])
    problems += found.problems
    files = found.code(source)
    for path, code in files.items():
        for name in imported_modules(code):
            if not react_modules.is_local(name) and react_libs.resolve(name) is None:
                problems.append(react_ui.unknown(name, path)
                                or f'{path} imports "{name}": not available offline{react_libs.instead(name)}; '
                                   f"available: {', '.join(react_libs.available())} (write the rest in the component)")
        problems += react_libs.name_problems(code, path)
    entry_code = files[present[0]]
    if not _DEFAULT.search(entry_code) and not _APP.search(entry_code):
        problems.append(f"{present[0]} needs a default export (export default function App() {{...}})")
    if not problems:
        compiled = react_compile.compile_many(list(files.items()))
        problems += [result.error for result in (compiled or {}).values() if result.error]
    return problems + size_problems(source)


@dataclass(frozen=True)
class Plan:
    path: str
    code: str
    libraries: list[str]                 # vendored names in load order
    preludes: dict[str, str]
    modules: dict[str, str]              # module -> global, for the page's require
    build: tuple[str, bytes] | None      # the compiled component, else None (Babel in the page)
    css: str                             # the Tailwind-style utilities the component uses
    ui: tuple[str, bytes] | None = None  # CarlEgid's UI components it imports (react_ui.py), else None
    ui_css: str = ""                     # their CSS (and the light theme pinned under a light-only Tailwind sheet)
    ui_labels: tuple[str, ...] = ()      # their visible labels, translated in the page
    postludes: dict[str, str] = field(default_factory=dict)   # inline scripts run after a library
    lib_css: str = ""                    # the style sheets the imported libraries bring (react-day-picker/style.css)
    others: dict[str, str] = field(default_factory=dict)      # the other files reached: path -> code (in-page Babel)
    links: dict[str, dict[str, str]] = field(default_factory=dict)   # file -> {relative import: artifact file}
    module_builds: tuple[tuple[str, bytes], ...] = ()         # the other files compiled (react_compile.module_file)
    own_css: str = ""                    # the .css files the component imports, in order
    icons: tuple[str, bytes] | None = None   # lucide-react with only the imported icons (react_icons.py), else None

    @property
    def vendored_files(self) -> list[str]:
        """The vendored files the version ships (lucide-react's whole bundle not when its icons ship alone)."""
        return [name for name in self.libraries if not (self.icons and name == react_icons.LIBRARY)]


def plan(source: Source) -> Plan:
    path = entry_of(source) or ENTRY
    found = react_modules.graph(source, path)
    files = found.code(source)
    code = files[path]
    modules = found.outside
    compiled = react_compile.compile_many(list(files.items()))
    usable = compiled is not None and all(result.code for result in compiled.values())
    build = react_compile.factory_file(compiled[path].code) if usable else None
    others = {name: text for name, text in files.items() if name != path}
    module_builds = tuple(react_compile.module_file(name, compiled[name].code) for name in others) if usable else ()
    libraries = react_libs.vendored_for(modules) + ([] if build else ["babel"])
    css = tailwind.stylesheet("\n".join(files.values()))
    ui_css = react_ui.stylesheet(modules)
    if ui_css and tailwind.LIGHT_ONLY in css:
        ui_css = react_ui.LIGHT + ui_css
    own_css = "\n".join(text_of(source, name) for name in found.styles)
    icons = react_icons.for_files(files.values()) if react_icons.LIBRARY in modules else None
    return Plan(path, code, libraries, react_libs.preludes_for(modules), react_libs.globals_for(modules), build, css,
                react_ui.bundle(modules), ui_css, react_ui.labels(modules), react_libs.postludes_for(modules),
                react_libs.styles_for(modules), others, found.links, module_builds, own_css, icons)


def _library_tag(chosen: Plan, name: str) -> str:
    if chosen.icons and name == react_icons.LIBRARY:
        return f'<script src="{escape(chosen.icons[0])}"></script>\n'
    return vendored.script_tags(name)


def _scripts(chosen: Plan) -> str:
    tags = "".join((f"<script>{chosen.preludes[name]}</script>\n" if name in chosen.preludes else "")
                   + _library_tag(chosen, name)
                   + (f"<script>{chosen.postludes[name]}</script>\n" if name in chosen.postludes else "")
                   for name in chosen.libraries)
    tags += f'<script src="{escape(chosen.ui[0])}"></script>\n' if chosen.ui else ""
    tags += "".join(f'<script src="{escape(built[0])}"></script>\n' for built in chosen.module_builds)
    return tags + (f'<script src="{escape(chosen.build[0])}"></script>\n' if chosen.build else "")


def render_page(source: Source, title: str = "", chosen: Plan | None = None, shared: bool = False) -> str:
    """The page; `shared`: its runtime as the kind's shared files (page_code(), kind_code.py), else inline."""
    chosen = chosen or plan(source)
    data = {"path": chosen.path, "modules": chosen.modules}
    data.update({"compiled": True} if chosen.build else {"code": chosen.code, "files": chosen.others})
    if chosen.links:
        data["links"] = chosen.links
    island = json_island(json.dumps(data, ensure_ascii=False))
    body = ('<div id="root"></div>\n<pre id="carlegid-error" class="carlegid-error" role="alert" hidden></pre>\n'
            + (page_text.island(chosen.ui_labels, common=False) + "\n" if chosen.ui_labels else "")
            + _scripts(chosen))
    css = chosen.lib_css + chosen.ui_css + chosen.css + chosen.own_css
    return kind_code.page(page_code(), title.strip() or "React component", body, island, css=css,
                          standalone=not shared, base=not chosen.css)


@cache
def page_code() -> kind_code.Code:
    """The page-independent part of every React page (kind_code.py): the runtime that mounts the component and the
    contrast guard (text always readable on its background), and the base style sheet; the same bytes for every
    component (its libraries, compiled code and own styles stay its own)."""
    return kind_code.build("react", asset("react.js") + "\n" + asset("contrast_guard.js"), REACT_CSS)


def render(source: Source, title: str = "") -> Files:
    chosen = plan(source)
    files = {path: data for path, data in kept_sources(source).items() if not vendored.is_vendored(path)}
    files.update(vendored.files(*chosen.vendored_files))
    for built in (chosen.icons, chosen.ui, *chosen.module_builds, chosen.build):
        if built:
            files[built[0]] = built[1]
    files.update(kind_code.files(page_code()))
    files["index.html"] = render_page(source, title, chosen, shared=True).encode("utf-8")
    return files


def standalone(source: Source, title: str = "") -> bytes:
    """One page with everything inlined: the libraries and the compiled component (or Babel)."""
    chosen = plan(source)
    html = vendored.inline(render_page(source, title, chosen), *chosen.vendored_files)
    for built in (chosen.icons, chosen.ui, *chosen.module_builds, chosen.build):
        if built:
            code = re.sub(r"</(script)", r"<\\/\1", built[1].decode("utf-8"), flags=re.IGNORECASE)
            html = html.replace(f'<script src="{escape(built[0])}"></script>', "<script>" + code + "</script>", 1)
    return html.encode("utf-8")


EXPORTS = {
    "jsx": text_export("jsx", "text/jsx; charset=utf-8",
                       lambda source, title: text_of(source, entry_of(source) or ENTRY).encode("utf-8")),
    "html": text_export("html", "text/html; charset=utf-8", standalone),
}

KIND = Kind("react", ENTRY, render, validate, EXPORTS,
            "One React component (App.jsx / App.tsx, default export) run offline with React 18 and its libraries")
