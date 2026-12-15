"""
Every example of the Vetrina, copied as the page's "Use as a base" copies it, on a staging copy in headless Chromium.

Between them the examples cover every kind a user may create (the test fails when a kind has no example), so this is
also the live check of each kind in the viewer: for every example, in the light and the dark theme,

  - the copy opens in the viewer's frame on the artifacts origin and shows content (text, a drawing or a picture),
    with no error box, no console error, no page exception, no failed request and NO request leaving this computer;
  - its miniature in the Vetrina (the example's own page) loads the same way.

Slow (a throwaway engine, a few minutes): pytest --run-slow tests/interface/test_artifacts_examples_staging.py.
CARLEGID_STAGING_SHOTS=<folder> keeps a screenshot of every copy in both themes, for a person to look at.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")

from tests.interface.staging_app import call  # noqa: E402
from tests.interface.test_artifacts_staging import (  # noqa: E402,F401  (the fixtures are shared)
    Watch,
    _frame,
    _open,
    app,
    browser,
    context,
    pytestmark,
)

CONTENT = """() => {
  const body = document.body;
  const text = body ? body.innerText.trim() : "";
  const drawn = document.querySelectorAll("svg, canvas, img, video, audio").length;
  return { text: text.slice(0, 200), length: text.length, drawn,
           error: document.querySelector(".carlegid-error, .error-box, #error")?.textContent || "" };
}"""


def _content(frame, timeout_s: float = 25.0) -> dict:
    """What the frame shows, once it shows something (some text, or a drawing, a picture or a player)."""
    deadline = time.monotonic() + timeout_s
    state: dict = {}
    while time.monotonic() < deadline:
        try:
            state = frame.evaluate(CONTENT)
        except playwright.Error:              # navigating: the frame's document is being replaced
            state = {}
        if state.get("error") or state.get("length", 0) >= 3 or state.get("drawn", 0):
            return state
        time.sleep(0.25)
    raise AssertionError(f"nothing shown: {json.dumps(state)[:600]}")


def _examples(app) -> list[dict]:
    status, found = call(app, app.token, "GET", "/api/artifacts/examples")
    assert status == 200 and found.get("examples"), (status, found)
    return found["examples"]


def _copy(app, example: dict) -> dict:
    files = [{"path": f["path"], **({"base64": f["base64"]} if "base64" in f else {"content": f["content"]})}
             for f in example["files"]]
    status, made = call(app, app.token, "POST", "/api/artifacts", {
        "title": example["title"], "description": example.get("description", ""), "kind": example["kind"],
        "files": files})
    assert status == 200, (example["name"], status, made)
    return made


def test_every_kind_has_an_example(app):
    status, kinds = call(app, app.token, "GET", "/api/artifacts/kinds")
    assert status == 200, kinds
    covered = {example["kind"] for example in _examples(app)}
    assert not set(kinds["kinds"]) - covered, f"kinds with no example: {sorted(set(kinds['kinds']) - covered)}"


@pytest.mark.parametrize("scheme", ["light", "dark"])
def test_every_example_opens_in_the_viewer(app, context, scheme):
    shots = Path(os.environ["CARLEGID_STAGING_SHOTS"]) if os.environ.get("CARLEGID_STAGING_SHOTS") else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    problems: dict[str, str] = {}
    for example in _examples(app):
        made = _copy(app, example)
        page, watch = _open(context, app, f"#/artifacts/{made['id']}")
        page.emulate_media(color_scheme=scheme)
        try:
            _handle, frame = _frame(page, made["id"])
            state = _content(frame)
            page.wait_for_timeout(800)               # late errors of the page's own script
            if state.get("error"):
                problems[example["name"]] = f"error box: {state['error'][:300]}"
            elif watch.problems:
                problems[example["name"]] = "; ".join(watch.problems)[:600]
            if shots:
                page.screenshot(path=str(shots / f"{example['name']}-{example['kind']}-{scheme}.png"))
        except (AssertionError, playwright.Error) as error:
            problems[example["name"]] = str(error)[:600]
        finally:
            page.close()
    assert not context.outside, context.outside
    assert not problems, json.dumps(problems, indent=1)


def test_every_miniature_of_the_vetrina_loads(app, context):
    problems: dict[str, str] = {}
    origin = f"http://127.0.0.1:{app.ports['artifacts_port']}"
    for example in _examples(app):
        page = context.new_page()
        watch = Watch(page)
        try:
            page.goto(origin + example["frame_url"] if example["frame_url"].startswith("/") else example["frame_url"])
            state = _content(page.main_frame)
            page.wait_for_timeout(500)
            if state.get("error") or watch.problems:
                problems[example["name"]] = (state.get("error") or "; ".join(watch.problems))[:600]
        except (AssertionError, playwright.Error) as error:
            problems[example["name"]] = str(error)[:600]
        finally:
            page.close()
    assert not context.outside, context.outside
    assert not problems, json.dumps(problems, indent=1)
