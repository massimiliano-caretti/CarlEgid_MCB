"""CarlEgid's own UI components for react artifacts (react_ui.py, ui/): "@/components/ui/<name>" and "@/lib/utils"
resolve offline to window.CarlEgidUI, a version ships only the components it imports (and what they build on), a
page that imports none is unchanged, misspelt components and names are refused with the near ones, and the visible
labels travel translated in the page."""

from __future__ import annotations

import json
import re

import pytest

from engine.assistant.artifacts import kinds
from engine.assistant.artifacts.kinds import react, react_compile, react_libs, react_ui, tailwind
from engine.assistant.artifacts.kinds.page_text import translations


def _app(imports: str, body: str = "<p>hi</p>") -> dict:
    return {"App.jsx": f'{imports}\nexport default function App() {{ return {body}; }}\n'}


@pytest.fixture(autouse=True)
def _in_page(monkeypatch):
    monkeypatch.setenv(react_compile.NODE_ENV, "off")          # fast: no node run for these checks


def test_every_component_has_its_files_and_defines_its_own_name():
    for name in react_ui.COMPONENTS:
        code = (react_ui.UI_DIR / f"{name}.js").read_text(encoding="utf-8")
        assert f'lib.define("{name}", ' in code, name
        assert code.startswith(f"// @/components/ui/{name}:"), name
    stems = {path.stem for path in react_ui.UI_DIR.glob("*.js")}
    assert stems == set(react_ui.COMPONENTS) | {"core", "utils"}
    assert set(react_ui.NEEDS) <= set(react_ui.COMPONENTS) and set(react_ui.ORDER) >= set(react_ui.COMPONENTS)
    assert set(react_ui.VENDORED) <= set(react_ui.COMPONENTS)


def test_a_component_maps_to_its_global_and_ships_alone():
    source = _app('import { Button } from "@/components/ui/button";\nimport { cn } from "@/lib/utils";',
                  "<Button className={cn('a', 'b')}>Go</Button>")
    assert react.validate(source) == []
    chosen = react.plan(source)
    assert chosen.modules["@/components/ui/button"] == "CarlEgidUI.button"
    assert chosen.modules["@/lib/utils"] == "CarlEgidUI.utils"
    # cn is clsx + tailwind-merge (as in shadcn/ui); the button needs nothing vendored
    assert chosen.libraries == ["react", "react-dom", "clsx", "tailwind-merge", "babel"]
    files = kinds.render("react", source)
    built = [path for path in files if path.startswith("_build/ui.")]
    assert len(built) == 1 and files[built[0]] == chosen.ui[1]
    code = files[built[0]].decode("utf-8")
    assert "// @/components/ui/button:" in code and "// @/components/ui/dialog:" not in code
    html = files["index.html"].decode("utf-8")
    assert ".cui-btn {" in html and ".cui-dialog {" not in html and "carlegid-texts" not in html
    assert html.index(f'src="{built[0]}"') > html.index('src="_vendor/react-dom')


def test_utils_alone_ships_the_core_only_and_needs_pull_their_parts():
    assert react_ui.pieces(["@/lib/utils"]) == ["core", "utils"]
    assert react_ui.pieces(["react", "lucide-react"]) == []
    assert react_ui.pieces(["@/components/ui/alert-dialog"]) == ["core", "button", "dialog", "alert-dialog"]
    assert react_ui.pieces(["@/components/ui/textarea", "@/components/ui/input"]) == ["core", "field", "input",
                                                                                      "textarea"]
    assert react_ui.pieces(["@/components/ui/sheet.jsx"]) == ["core", "dialog", "sheet"]


def test_a_page_that_imports_none_of_them_carries_nothing_of_them():
    for source in (_app('import React from "react";'), _app('import { Camera } from "lucide-react";',
                                                           '<div className="p-4 flex gap-2"><Camera/></div>')):
        chosen = react.plan(source)
        assert chosen.ui is None and chosen.ui_css == "" and chosen.ui_labels == ()
        files = kinds.render("react", source)
        assert not any(path.startswith("_build/ui.") for path in files)
        html = files["index.html"].decode("utf-8")
        assert "cui-" not in html and "CarlEgidUI" not in html and "carlegid-texts" not in html


def test_unknown_components_are_refused_with_the_near_names():
    problems = react.validate(_app('import { Button } from "@/components/ui/buton";'))
    assert len(problems) == 1
    assert problems[0].startswith('App.jsx imports "@/components/ui/buton": no such component (did you mean '
                                  '@/components/ui/button?)')
    assert "@/components/ui/<accordion|alert|" in problems[0] and "@/lib/utils" in problems[0]
    problems = react.validate(_app('import { Menubar } from "@/components/ui/menubar";'))
    assert "no such component; available:" in problems[0]
    problems = react.validate(_app('import axios from "axios";'))
    assert "@/components/ui/<name>, @/lib/utils" in problems[0]                  # the list names them once


def test_named_imports_are_checked_against_the_component():
    problems = react.validate(_app('import { Card, CardBody, CardTitel } from "@/components/ui/card";'))
    assert problems == ['App.jsx: "@/components/ui/card" has no export CardBody (did you mean CardContent?)',
                        'App.jsx: "@/components/ui/card" has no export CardTitel (did you mean CardTitle, CardFooter, '
                        'Card?)']
    assert react_libs.name_problems('import { Button, type ButtonProps, ButtonProps as P } from '
                                    '"@/components/ui/button";', "App.tsx") == []
    assert react_libs.name_problems('import { cn, clsx } from "@/lib/utils";', "App.jsx") == [
        'App.jsx: "@/lib/utils" has no export clsx']


def test_the_dialog_close_label_travels_translated():
    source = _app('import { Dialog, DialogContent } from "@/components/ui/dialog";',
                  "<Dialog><DialogContent>x</DialogContent></Dialog>")
    chosen = react.plan(source)
    assert chosen.ui_labels == (react_ui.CLOSE,)
    html = react.render_page(source)
    island = json.loads(re.search(r'<script type="application/json" id="carlegid-texts">(.*?)</script>', html).group(1))
    assert island["it"]["Close"] == "Chiudi" and island["de"]["Close"] == "Schließen"
    found = translations((react_ui.CLOSE,), False)
    assert len(found) == 17 and all(found[code].get("Close") for code in found)


def test_a_light_only_tailwind_page_pins_the_components_light():
    light = _app('import { Card } from "@/components/ui/card";',
                 '<Card className="p-4 mt-2 rounded-xl bg-white text-gray-900">x</Card>')
    themed = _app('import { Card } from "@/components/ui/card";', '<Card className="p-4 mt-2 rounded-xl">x</Card>')
    assert react_ui.LIGHT not in react.plan(themed).ui_css           # no colour of its own: follows the theme
    dark = _app('import { Card } from "@/components/ui/card";', '<Card className="p-4 mt-2 dark:bg-black">x</Card>')
    plain = _app('import { Card } from "@/components/ui/card";', "<Card>x</Card>")
    assert react.plan(light).ui_css.startswith(react_ui.LIGHT) and tailwind.LIGHT_ONLY in react.plan(light).css
    assert react_ui.LIGHT not in react.plan(dark).ui_css and react_ui.LIGHT not in react.plan(plain).ui_css
    html = react.render_page(light)
    assert html.index(".cui-card {") < html.index(".p-4")                # a utility the component adds wins


def test_the_standalone_export_inlines_the_components():
    source = _app('import { Badge } from "@/components/ui/badge";', "<Badge>new</Badge>")
    exported = kinds.export("react", "html", source, "Badge")
    assert exported.ok and b'src="_build/ui.' not in exported.content
    assert b"// @/components/ui/badge:" in exported.content and b".cui-badge {" in exported.content


def test_the_form_drawer_otp_and_resizable_bring_their_library_and_labels():
    assert react_ui.pieces(["@/components/ui/form"]) == ["core", "form", "label"]          # FormLabel is the Label
    cases = {"form": ("react-hook-form", (react_ui.REQUIRED, react_ui.INVALID)), "drawer": ("vaul", ()),
             "input-otp": ("input-otp", ()), "resizable": ("react-resizable-panels", (react_ui.DRAG_TO_RESIZE,))}
    for name, (library, labels) in cases.items():
        first = react_ui.COMPONENTS[name][0]
        chosen = react.plan(_app(f'import {{ {first} }} from "@/components/ui/{name}";'))
        assert chosen.libraries == ["react", "react-dom", library, "babel"], name
        assert chosen.modules[f"@/components/ui/{name}"] == f"CarlEgidUI.{name}" and chosen.ui_labels == labels
    found = translations((react_ui.REQUIRED, react_ui.INVALID, react_ui.DRAG_TO_RESIZE), False)
    assert len(found) == 17 and all(len(found[code]) == 3 for code in found)
    assert found["it"]["Required"] == "Obbligatorio"
    # the drawer's popup placement is its own: a page without it keeps the core's Portal and layers
    assert "lib.Portal = " not in "".join(react_ui._read(f"{piece}.js") for piece in react_ui.pieces(
        ["@/components/ui/select", "@/components/ui/dialog"]))


def test_a_schema_library_import_is_refused_with_what_to_write_instead():
    problems = react.validate(_app('import { useForm } from "react-hook-form";\nimport { z } from "zod";'))
    assert len(problems) == 1 and 'imports "zod": not available offline (validate with FormField rules=' in problems[0]
