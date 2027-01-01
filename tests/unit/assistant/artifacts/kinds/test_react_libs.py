"""The libraries a react artifact imports: mapped to their vendored globals, shipped only when imported, their named
imports checked; the component compiled at publish with Node.js (a syntax error refused with its line), and the
in-page Babel kept when Node.js is missing."""

from __future__ import annotations

import json
import shutil

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import react, react_compile, react_libs, vendored

HAS_NODE = shutil.which("node") is not None
needs_node = pytest.mark.skipif(not HAS_NODE, reason="node is not installed")


def _app(imports: str, body: str = "<p>hi</p>") -> str:
    return f'{imports}\nexport default function App() {{ return {body}; }}\n'


@pytest.mark.parametrize(("statement", "module", "global_name", "files"), [
    ('import { Camera, CameraIcon, LucideHome } from "lucide-react";', "lucide-react", "LucideReact",
     ["lucide-react"]),
    ('import { LineChart, Line } from "recharts";', "recharts", "Recharts", ["react-is", "recharts"]),
    ('import _ from "lodash";', "lodash", "_", ["lodash"]),
    ('import debounce from "lodash/debounce";', "lodash/debounce", "_.debounce", ["lodash"]),
    ('import Papa from "papaparse";', "papaparse", "Papa", ["papaparse"]),
    ('import * as XLSX from "xlsx";', "xlsx", "XLSX", ["xlsx"]),
    ('import * as d3 from "d3";', "d3", "d3", ["d3"]),
    ('import { scaleLinear } from "d3-scale";', "d3-scale", "d3", ["d3"]),
    ('import { evaluate, sqrt } from "mathjs";', "mathjs", "math", ["mathjs"]),
    ('import * as THREE from "three";', "three", "THREE", ["three"]),
    ('import { OrbitControls } from "three/examples/jsm/controls/OrbitControls";',
     "three/examples/jsm/controls/OrbitControls", "ThreeOrbitControls", ["three", "three-orbit-controls"]),
    ('import { OrbitControls } from "three/addons/controls/OrbitControls.js";',
     "three/addons/controls/OrbitControls.js", "ThreeOrbitControls", ["three", "three-orbit-controls"]),
    ('import { Chart, registerables } from "chart.js";', "chart.js", "Chart", ["chart.js"]),
    ('import Chart from "chart.js/auto";', "chart.js/auto", "Chart", ["chart.js"]),
    ('import { motion, AnimatePresence } from "framer-motion";', "framer-motion", "Motion", ["framer-motion"]),
    ('import { motion } from "motion/react";', "motion/react", "Motion", ["framer-motion"]),
    ('import clsx from "clsx";', "clsx", "clsx", ["clsx"]),
    ('import { twMerge } from "tailwind-merge";', "tailwind-merge", "tailwindMerge", ["tailwind-merge"]),
    ('import { cva, type VariantProps } from "class-variance-authority";', "class-variance-authority",
     "classVarianceAuthority", ["clsx", "class-variance-authority"]),
    ('import { format, addDays } from "date-fns";', "date-fns", "dateFns", ["date-fns"]),
    ('import { DayPicker } from "react-day-picker";', "react-day-picker", "ReactDayPicker",
     ["date-fns", "react-day-picker"]),
    ('import { Toaster, toast } from "sonner";', "sonner", "Sonner", ["sonner"]),
    ('import useEmblaCarousel from "embla-carousel-react";', "embla-carousel-react", "EmblaCarouselReact",
     ["embla-carousel-react"]),
    ('import { Command } from "cmdk";', "cmdk", "Cmdk", ["cmdk"]),
    ('import { useForm, Controller } from "react-hook-form";', "react-hook-form", "ReactHookForm", ["react-hook-form"]),
    ('import { Drawer } from "vaul";', "vaul", "Vaul", ["vaul"]),
    ('import { OTPInput, REGEXP_ONLY_DIGITS } from "input-otp";', "input-otp", "InputOTP", ["input-otp"]),
    ('import { Group, Panel, Separator } from "react-resizable-panels";', "react-resizable-panels",
     "ReactResizablePanels", ["react-resizable-panels"]),
])
def test_each_library_maps_to_its_global_and_ships_alone(statement, module, global_name, files, monkeypatch):
    monkeypatch.setenv(react_compile.NODE_ENV, "off")
    source = {"App.jsx": _app(statement)}
    assert react.validate(source) == []
    chosen = react.plan(source)
    assert chosen.modules[module] == global_name
    assert chosen.libraries == ["react", "react-dom", *files, "babel"]
    rendered = kinds.render("react", source)
    shipped = {path for path in rendered if path.startswith("_vendor/") and not path.startswith("_vendor/carlegid-")}
    assert shipped == {vendored.path_of(name) for name in chosen.vendored_files}
    # lucide-react ships only the icons imported (react_icons.py), its whole bundle never
    assert chosen.vendored_files == [name for name in chosen.libraries if name != "lucide-react"]
    assert (chosen.icons is not None) == (module == "lucide-react")


def test_a_page_that_imports_nothing_loads_react_alone(monkeypatch):
    monkeypatch.setenv(react_compile.NODE_ENV, "off")
    assert react.plan({"App.jsx": _app('import React from "react";')}).libraries == ["react", "react-dom", "babel"]


def test_lucide_gets_its_react_global_first():
    source = {"App.jsx": _app('import { Camera } from "lucide-react";')}
    html = react.render_page(source)
    assert html.index("window.react = window.React") < html.index(react.plan(source).icons[0])


def test_unknown_modules_and_missing_names_are_refused_briefly():
    problems = react.validate({"App.jsx": _app('import axios from "axios";')})
    assert problems == [f'App.jsx imports "axios": not available offline; available: '
                        f'{", ".join(react_libs.available())} (write the rest in the component)']
    problems = react.validate({"App.jsx": _app('import { Camra, Home } from "lucide-react";\n'
                                               'import { LineChar } from "recharts";')})
    assert len(problems) == 2
    assert 'no export Camra' in problems[0] and "Camera" in problems[0]
    assert 'no export LineChar' in problems[1] and "LineChart" in problems[1]
    assert react_libs.name_problems('import { type Props, debounce as d } from "lodash";', "App.tsx") == []
    problems = react.validate({"App.jsx": _app('import { zodResolver } from "@hookform/resolvers/zod";\n'
                                               'import * as z from "zod";')})
    assert len(problems) == 2 and all("not available offline (validate with FormField rules={{ required:" in problem
                                      for problem in problems)


def test_every_listed_library_has_its_exports_listed():
    for module, library in react_libs.LIBRARIES.items():
        if library.files:
            assert vendored.exported(module), module


@needs_node
def test_the_component_is_compiled_at_publish(parse_html, monkeypatch):
    monkeypatch.delenv(react_compile.NODE_ENV, raising=False)
    source = {"App.tsx": 'import { Camera } from "lucide-react";\ntype P = { n: number };\n'
                         'export default function App({ n }: P) { return <Camera size={n} />; }\n'}
    assert react.validate(source) == []
    files = kinds.render("react", source)
    built = [path for path in files if path.startswith("_build/app.")]
    assert len(built) == 1 and "_vendor/babel.min.js" not in files
    code = files[built[0]].decode("utf-8")
    assert code.startswith(react_compile.FACTORY) and "createElement" in code and "type P" not in code
    html = files["index.html"].decode("utf-8")
    page = parse_html(html)
    sources = [found.get("src") for name, found in page.tags if name == "script" and found.get("src")]
    assert sources[-2:] == [built[0], react.page_code().script[0]]    # then the runtime (shared kind code)
    island = json.loads(next(text for text in page.scripts if '"compiled"' in text))
    assert island["compiled"] is True and "code" not in island
    standalone = kinds.export("react", "html", source, "Icon")
    assert standalone.ok and b'src="_build/' not in standalone.content and react_compile.FACTORY.encode() in \
        standalone.content


@needs_node
def test_a_syntax_error_is_refused_with_its_line(monkeypatch):
    monkeypatch.delenv(react_compile.NODE_ENV, raising=False)
    code = 'import React from "react";\nexport default function App() {\n  return <div>{1 +</div>;\n}\n'
    problems = react.validate({"App.jsx": code})
    assert len(problems) == 1
    assert problems[0].startswith("App.jsx line 3, column ") and "Unexpected token" in problems[0]
    assert "3 | return <div>{1 +</div>;" in problems[0] and "(3:" not in problems[0]


def test_without_node_the_page_compiles_it(monkeypatch):
    monkeypatch.setattr(react_compile, "node_program", lambda: None)
    assert react_compile.compile_component("App.jsx", "export default () => <p/>;") is None
    files = kinds.render("react", {"App.jsx": _app("")})
    assert "_vendor/babel.min.js" in files and not any(path.startswith("_build/") for path in files)


def test_a_failed_run_falls_back_to_the_page(monkeypatch):
    def broken(node, path, code):
        raise OSError("no sandbox")
    monkeypatch.setattr(react_compile, "node_program", lambda: "/usr/bin/node")
    monkeypatch.setattr(react_compile, "_run", broken)
    assert react_compile.compile_component("App.jsx", "export default () => <p/>;\n// unique 1") is None


def test_stale_generated_files_leave_the_next_version():
    from engine.assistant.artifacts import rendering
    manifest = {"App.jsx": {}, "index.html": {}, "_vendor/recharts-3.10.1.js": {}, "_build/app.0.js": {}}
    source = _app('import React from "react";').encode()

    class Change:
        path, data = "App.jsx", source
    rendering.rendered_changes("react", "", manifest, [Change()], lambda path, entry: b"")
    assert "_vendor/recharts-3.10.1.js" not in manifest and "_build/app.0.js" not in manifest


def test_chart_js_gets_the_namespaces_its_browser_build_leaves_out_and_a_style_sheet_import_ships_css():
    html = react.render_page({"App.jsx": _app('import { Chart, registerables } from "chart.js";')})
    assert html.index(vendored.path_of("chart.js")) < html.index("C.registerables=[")     # just after the library
    source = {"App.jsx": _app('import { DayPicker } from "react-day-picker";\nimport "react-day-picker/style.css";')}
    assert react.validate(source) == []
    chosen = react.plan(source)
    assert chosen.modules["react-day-picker/style.css"] == "Object" and ".rdp-root" in chosen.lib_css
    assert vendored.path_of("react-day-picker-css") not in kinds.render("react", source)
    assert ".rdp-root" in react.render_page(source)
    plain = react.plan({"App.jsx": _app('import { DayPicker } from "react-day-picker";')})
    assert plain.lib_css == "" and plain.postludes == {}
