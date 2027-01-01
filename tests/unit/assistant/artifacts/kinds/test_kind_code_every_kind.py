"""Every kind's page carries its own data only (kind_code.py): each example of the Vetrina renders a small index.html,
its kind code, editor and tools are files with the same bytes for every page of the kind, all of them served by the
artifacts origin's one shared address (every variant: a quiz with a timer, a dashboard with tables, a form that
collects), and the exports still are one self-contained file."""

from __future__ import annotations

import re

import pytest

from engine.assistant.artifacts import kinds, serving
from engine.assistant.artifacts.examples import EXAMPLES, rendered, source
from engine.assistant.artifacts.kinds import kind_code

SHARED = re.compile(r"_vendor/carlegid-[a-z]+(?:-[a-z]+)?\.[0-9a-f]{16}\.(?:js|css)")
# index.html of the example before (2026-12-22, every script, style and label inline) -> its limit now
PAGES = {"home_budget": (120_795, 20_000), "solar_system": (239_590, 25_000), "lemon_risotto": (184_061, 20_000),
         "app_wireframe": (171_062, 25_000), "project_board": (140_353, 25_000), "lighthouse_story": (197_347, 15_000),
         "water_cycle_map": (148_093, 20_000), "launch_board": (147_452, 12_000), "weather_station_map": (106_802, 15_000),
         "space_race_timeline": (74_897, 17_000), "planets_quiz": (66_066, 20_000), "mortgage_calculator": (52_062, 12_000),
         "heat_pump_explainer": (57_775, 17_000), "water_cycle_audio": (88_923, 35_000), "sign_in_flow": (35_701, 9_000),
         "mountain_sunrise": (30_628, 10_000), "kitchen_renovation": (34_960, 13_000), "debounce": (23_842, 10_000),
         "coffee_infographic": (18_720, 9_000), "focus_timer": (16_557, 6_000)}
INLINE_CODE = 6_000          # the most a page's own inline scripts may weigh (its data islands not counted)


def _inline_code(html: str) -> int:
    return sum(len(found) for found in re.findall(r"<script>(.*?)</script>", html, re.S))


@pytest.mark.parametrize("example", [example for example in EXAMPLES if example.kind in kind_code.SHARED],
                         ids=lambda example: example.name)
def test_every_kind_ships_its_code_as_shared_files(example):
    files = rendered(example.name)
    html = files["index.html"].decode("utf-8")
    before, limit = PAGES.get(example.name, (None, 60_000))
    assert len(html) < limit, (example.name, len(html), before)
    assert _inline_code(html) < INLINE_CODE, example.name
    own = sorted(path for path in files if SHARED.fullmatch(path))
    assert any(re.fullmatch(r"_vendor/carlegid-[a-z]+\.[0-9a-f]{16}\.js", path) for path in own), own     # its script
    for path in own:                                     # the artifacts origin serves every one of them
        name = path.removeprefix("_vendor/")
        assert serving.shared_vendor_file(name) == (files[path], "text/css" if name.endswith(".css")
                                                    else "text/javascript"), path
    pointed = serving.shared_vendor(html)                # the owner's page loads them from the one address
    assert not re.search(r'(?:src|href|data-[a-z-]+)="_vendor/carlegid-', pointed), example.name
    other = kinds.render(example.kind, source(example.name), "Another title")
    assert all(other[path] == files[path] for path in own if path in other)       # the same bytes for every page


@pytest.mark.parametrize("example", [example for example in EXAMPLES
                                     if example.kind in kind_code.SHARED and example.kind not in ("notebook",)],
                         ids=lambda example: example.name)
def test_the_html_export_and_a_page_printed_alone_carry_their_code(example, parse_html):
    exported = kinds.export(example.kind, "html", source(example.name), example.title)
    if exported.ok and exported.media_type.startswith("text/html"):
        page = exported.content.decode("utf-8")
        assert not re.search(r'(?:src|href)="_vendor/carlegid-', page), example.name      # (a tool's file it loads
        assert parse_html(page).self_contained(), example.name                            # on demand may be named)
    files = rendered(example.name)
    alone = kind_code.inline_files(files["index.html"].decode("utf-8"), files)
    assert not re.search(r'(?:src|href)="_vendor/carlegid-', alone), example.name


def test_every_variant_and_part_of_a_kind_is_served():
    from engine.assistant.artifacts.kinds import dashboard, form, quiz
    for module in (quiz, dashboard, form):
        for code in module.shared_codes():
            for path, data in kind_code.files(code).items():
                assert kind_code.shared_file(path.removeprefix("_vendor/"))[0] == data, path
    assert len({code.script[0] for code in quiz.shared_codes()}) == 8
    editor = {part[0] for code in quiz.shared_codes() for part in code.parts}
    assert len(editor) == 1 and next(iter(editor)).startswith("_vendor/carlegid-quiz-edit.")


def test_the_shared_address_points_every_data_attribute_of_a_tag():
    from engine.assistant.artifacts.kinds import code
    shared = code.page_code()
    run = next(path for path, _ in shared.parts if "-run." in path)
    page = (f'<main class="code" data-run="{run}" data-md="_vendor/marked-12.0.2.min.js" '
            f'data-editor="_vendor/codemirror-6.44.2.min.js" data-other="_vendor/carlegid-code.0123456789abcdef.js">')
    pointed = serving.shared_vendor(page)
    for name in (run.removeprefix("_vendor/"), "marked-12.0.2.min.js", "codemirror-6.44.2.min.js"):
        assert f'="{serving.SHARED_VENDOR}{name}"' in pointed, name
    assert 'data-other="_vendor/carlegid-code.0123456789abcdef.js"' in pointed      # an older page's own copy
    assert serving.shared_vendor('<p>src="_vendor/marked-12.0.2.min.js"</p>') == '<p>src="_vendor/marked-12.0.2.min.js"</p>'


# the bytes of an artifact that are its own (its page and its _build/ data, what a second one of the kind downloads)
# -> before (2026-12-22, the editor and the tools were _build/ files of every artifact) and the limit now
OWN = {"home_budget": (254_211, 22_000), "solar_system": (335_138, 27_000), "debounce": (131_771, 12_000),
       "kitchen_renovation": (105_821, 16_000), "planets_quiz": (205_036, 22_000), "coffee_infographic": (130_427, 13_000),
       "space_race_timeline": (178_778, 20_000), "mortgage_calculator": (254_569, 15_000),
       "heat_pump_explainer": (152_065, 18_000)}


@pytest.mark.parametrize("example", [example for example in EXAMPLES if example.kind in kind_code.SHARED],
                         ids=lambda example: example.name)
def test_a_second_artifact_of_a_kind_downloads_its_page_and_data_only(example):
    files = rendered(example.name)
    build = [path for path in files if path.startswith("_build/")]
    assert not [path for path in build if re.search(r"-(?:edit|run|format|save|words)\.", path)], build
    if example.name in OWN:
        own = sum(len(files[path]) for path in ["index.html", *build])
        before, limit = OWN[example.name]
        assert own < limit, (example.name, own, before)


def test_the_code_kinds_editor_library_is_one_address_for_every_page():
    files = rendered("debounce")
    page = serving.shared_vendor(files["index.html"].decode("utf-8"))
    assert f'data-editor="{serving.SHARED_VENDOR}codemirror-' in page
    assert not any(b"EditorView" in data for path, data in files.items() if path.startswith("_build/"))
