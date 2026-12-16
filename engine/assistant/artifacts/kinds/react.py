"""
The react kind: one JSX / TSX component file (App.jsx, App.tsx, App.js or App.ts) whose default export is a React
component, shown as a page, like a React artifact. Works offline: React 18, ReactDOM, Babel and the libraries a
component may import (react_libs.py: lucide-react, recharts, lodash, papaparse, xlsx, d3, mathjs, three, chart.js,
framer-motion, react-hook-form...) are vendored (vendored.py) and shipped as files of the version; a version ships
only the libraries its component imports. CarlEgid's own UI components (react_ui.py: "@/components/ui/button"...
with shadcn/ui's names) ship the same way, as _build/ui.<sha>.js and their CSS in the page, only those imported.

  publish     the component is compiled once on the server (react_compile.py: the vendored Babel in Node.js, in the
              sandbox) into _build/app.<sha>.js; a syntax error refuses the publish with its line. Without Node.js the
              page compiles it in the browser with the vendored Babel (3 MB more per page, as before)
  the page    loads _vendor/react, _vendor/react-dom, the imported libraries, then the compiled component (or Babel),
              then assets/react.js runs it with `require` mapping each module to its global (the JSON island's
              "modules") and mounts the default export (or a component named App) under an error boundary.
              Tailwind-style class names get their CSS written at publish (tailwind.py). Syntax, load and render
              errors are shown in the page and thrown again so the page's error handler sees them.
  validate    exactly one entry file; every import is one of the vendored modules or of the UI components (anything
              else is refused with its name and the list, a misspelt component with the near names); named imports a
              library or a component does not export; a default export or a component named App; the syntax (when
              Node.js is here)
  EXPORTS     jsx (the component as written), html (one standalone page with the libraries inlined)
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from html import escape

from engine.assistant.artifacts.kinds import page_text, react_compile, react_libs, react_ui, tailwind, vendored
from engine.assistant.artifacts.kinds.base import (Files, Kind, Source, asset, kept_sources, size_problems,
                                                   text_export, text_of)
from engine.assistant.artifacts.kinds.theme import json_island, page

ENTRY = "App.jsx"
ENTRIES = ("App.jsx", "App.tsx", "App.js", "App.ts")
MODULES = tuple(react_libs.LIBRARIES)
LIBRARIES = ("react", "react-dom", "babel")          # what a page that imports nothing loads without Node.js

_COMMENTS = re.compile(r"/\*.*?\*/|(?<![:\"'\w])//[^\n]*", re.S)
# a statement starts a line or follows a ";" / "}" on the same line (a one-line component: import ...; export default ...)
_START = r"(?:^|(?<=[;}]))\s*"
_IMPORTS = (
    re.compile(_START + r"""import\s+(?:type\s+)?(?:[\w$*{}\s,]+?\s+from\s+)?["']([^"']+)["']""", re.M),
    re.compile(_START + r"""export\s+(?:type\s+)?(?:\*(?:\s+as\s+[\w$]+)?|\{[^}]*\})\s+from\s+["']([^"']+)["']""", re.M),
    re.compile(r"""(?<![\w$.])(?:require|import)\s*\(\s*["']([^"']+)["']\s*\)"""),
)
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


def imported_modules(code: str) -> list[str]:
    """The modules the component imports, re-exports or requires, in order, each once (comments ignored)."""
    text = _COMMENTS.sub(" ", code)
    found = sorted(((match.start(), match.group(1)) for pattern in _IMPORTS for match in pattern.finditer(text)))
    return list(dict.fromkeys(name for _, name in found))


def validate(source: Source) -> list[str]:
    present = [path for path in ENTRIES if path in source]
    if not present:
        return [f"a react artifact needs {ENTRY} (one component file, its default export the component; "
                f"or App.tsx)"] + size_problems(source)
    problems = [f"give only one component file, not {', '.join(present)}"] if len(present) > 1 else []
    code = text_of(source, present[0])
    for name in imported_modules(code):
        if react_libs.resolve(name) is None:
            problems.append(react_ui.unknown(name, present[0])
                            or f'{present[0]} imports "{name}": not available offline{react_libs.instead(name)}; '
                               f"available: {', '.join(react_libs.available())} (write the rest in the component)")
    problems += react_libs.name_problems(code, present[0])
    if not _DEFAULT.search(code) and not _APP.search(code):
        problems.append(f"{present[0]} needs a default export (export default function App() {{...}})")
    if not problems:
        compiled = react_compile.compile_component(present[0], code)
        if compiled is not None and compiled.error:
            problems.append(compiled.error)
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


def plan(source: Source) -> Plan:
    path = entry_of(source) or ENTRY
    code = text_of(source, path)
    modules = imported_modules(code)
    compiled = react_compile.compile_component(path, code)
    build = react_compile.factory_file(compiled.code) if compiled is not None and compiled.code else None
    libraries = react_libs.vendored_for(modules) + ([] if build else ["babel"])
    css = tailwind.stylesheet(code)
    ui_css = react_ui.stylesheet(modules)
    if ui_css and tailwind.LIGHT_ONLY in css:
        ui_css = react_ui.LIGHT + ui_css
    return Plan(path, code, libraries, react_libs.preludes_for(modules), react_libs.globals_for(modules), build, css,
                react_ui.bundle(modules), ui_css, react_ui.labels(modules), react_libs.postludes_for(modules),
                react_libs.styles_for(modules))


def _scripts(chosen: Plan) -> str:
    tags = "".join((f"<script>{chosen.preludes[name]}</script>\n" if name in chosen.preludes else "")
                   + vendored.script_tags(name)
                   + (f"<script>{chosen.postludes[name]}</script>\n" if name in chosen.postludes else "")
                   for name in chosen.libraries)
    tags += f'<script src="{escape(chosen.ui[0])}"></script>\n' if chosen.ui else ""
    return tags + (f'<script src="{escape(chosen.build[0])}"></script>\n' if chosen.build else "")


def render_page(source: Source, title: str = "", chosen: Plan | None = None) -> str:
    chosen = chosen or plan(source)
    data = {"path": chosen.path, "modules": chosen.modules}
    data.update({"compiled": True} if chosen.build else {"code": chosen.code})
    island = json_island(json.dumps(data, ensure_ascii=False))
    body = ('<div id="root"></div>\n<pre id="carlegid-error" class="carlegid-error" role="alert" hidden></pre>\n'
            + (page_text.island(chosen.ui_labels, common=False) + "\n" if chosen.ui_labels else "")
            + _scripts(chosen))
    script = asset("react.js") + "\n" + asset("contrast_guard.js")      # text always readable on its background
    return page(title.strip() or "React component", body, REACT_CSS + chosen.lib_css + chosen.ui_css + chosen.css,
                script, island,
                base=not chosen.css)


def render(source: Source, title: str = "") -> Files:
    chosen = plan(source)
    files = {path: data for path, data in kept_sources(source).items() if not vendored.is_vendored(path)}
    files.update(vendored.files(*chosen.libraries))
    for built in (chosen.ui, chosen.build):
        if built:
            files[built[0]] = built[1]
    files["index.html"] = render_page(source, title, chosen).encode("utf-8")
    return files


def standalone(source: Source, title: str = "") -> bytes:
    """One page with everything inlined: the libraries and the compiled component (or Babel)."""
    chosen = plan(source)
    html = vendored.inline(render_page(source, title, chosen), *chosen.libraries)
    for built in (chosen.ui, chosen.build):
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
