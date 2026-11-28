"""
Progressive typing of interface/js (AR-34), no build step:

  - interface/jsconfig.json: strict false, checkJs false (a file is checked because it starts with `// @ts-check`),
    its "include" = the generated declarations + exactly the checked files;
  - the checked files: every one starts with `// @ts-check`, every interface file with that line is listed, and their
    number only grows (CHECKED_FILES_MIN: raised when a file is added, never lowered);
  - interface/js/types/*.d.ts are current with docs/stream_events.schema.json and docs/openapi.json
    (scripts/dev/js_typedefs.py), and nothing the browser loads refers to them;
  - with a TypeScript on this computer (scripts/dev/check_js_types.mjs finds one; never installed by the tests) the
    checked files have no error, and a probe reading a field the event registry does not declare is an error.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = ROOT / "interface"
CHECKER = ROOT / "scripts" / "dev" / "check_js_types.mjs"
DECLARATIONS = "js/types/*.d.ts"
CHECKED_FILES_MIN = 5                     # the ratchet: raised when a file is checked, never lowered
FIRST_LINE = "// @ts-check"


def jsconfig() -> dict:
    return json.loads((INTERFACE / "jsconfig.json").read_text(encoding="utf-8"))


def checked_files() -> list[str]:
    return [name for name in jsconfig()["include"] if name != DECLARATIONS]


def test_jsconfig_is_progressive_and_not_strict():
    options = jsconfig()["compilerOptions"]
    assert options["strict"] is False and options["checkJs"] is False and options["noEmit"] is True
    assert jsconfig()["include"][0] == DECLARATIONS


def test_checked_files_start_with_ts_check_and_only_grow():
    listed = checked_files()
    assert len(listed) >= CHECKED_FILES_MIN, "a checked file was dropped: the list only grows"
    assert len(set(listed)) == len(listed)
    for name in listed:
        lines = (INTERFACE / name).read_text(encoding="utf-8").splitlines()
        assert lines and lines[0] == FIRST_LINE, name
    marked = sorted(str(path.relative_to(INTERFACE)) for path in (INTERFACE / "js").rglob("*.js")
                    if path.read_text(encoding="utf-8").startswith(FIRST_LINE))
    assert marked == sorted(listed), "list every `// @ts-check` file in interface/jsconfig.json (and only those)"
    assert {"js/api/engine_client.js", "js/chat_events.js", "js/state/app_state.js"} <= set(listed)


def test_declarations_are_current_and_never_loaded_by_the_browser():
    sys.path.insert(0, str(ROOT / "scripts" / "dev"))
    try:
        import js_typedefs
    finally:
        sys.path.remove(str(ROOT / "scripts" / "dev"))
    for path, text in js_typedefs.generated().items():
        assert path.read_text(encoding="utf-8") == text, f"run python scripts/dev/js_typedefs.py ({path.name})"
    events = (INTERFACE / "js" / "types" / "stream_events.d.ts").read_text(encoding="utf-8")
    assert "export type ChatStreamEvent =" in events and 'type: "resume";' in events
    assert "export type Conversation = {" in (INTERFACE / "js" / "types" / "api.d.ts").read_text(encoding="utf-8")
    # Only JSDoc refers to them (`import("./types/...")` inside a comment): no module import, no <script>, no cache entry
    loaded = re.compile(r"""^\s*import\s.*["'][^"']*types/|<script[^>]*types/|["'][^"']*types/[^"']*\.d\.ts["']""")
    shipped = [INTERFACE / "index.html", INTERFACE / "service-worker.js", *(INTERFACE / "js").rglob("*.js")]
    for path in shipped:
        for line in path.read_text(encoding="utf-8").splitlines():
            assert not loaded.search(line), (path, line)


def _typescript_available() -> bool:
    if not shutil.which("node"):
        return False
    done = subprocess.run(["node", str(CHECKER), str(ROOT / "no-such-jsconfig.json")], capture_output=True,
                          text=True, timeout=60)
    return done.returncode != 2


@pytest.fixture(scope="module")
def typescript():
    if not _typescript_available():
        pytest.skip("no TypeScript on this computer (scripts/dev/js_types: npm install needs the owner's OK)")


def test_checked_files_have_no_type_error(typescript):
    done = subprocess.run(["node", str(CHECKER)], capture_output=True, text=True, timeout=300, cwd=ROOT)
    assert done.returncode == 0, done.stdout[-4000:] + done.stderr[-2000:]
    assert " 0 error(s)" in done.stdout


def test_a_field_the_registry_does_not_declare_is_an_error(typescript, tmp_path):
    types = (INTERFACE / "js" / "types" / "stream_events").as_posix()
    (tmp_path / "probe.js").write_text(
        FIRST_LINE + "\n"
        f'/** @param {{import("{types}").ChatStreamEvent}} event */\n'
        "export function probe(event) {\n"
        '  if (event.type === "token") return event.text.length;\n'
        '  if (event.type === "resume") return event.not_a_registry_field;\n'
        "  return 0;\n"
        "}\n", encoding="utf-8")
    config = {**jsconfig(), "include": ["probe.js"]}
    (tmp_path / "jsconfig.json").write_text(json.dumps(config), encoding="utf-8")
    done = subprocess.run(["node", str(CHECKER), str(tmp_path / "jsconfig.json")], capture_output=True, text=True,
                          timeout=300)
    assert done.returncode == 1 and "probe.js:5" in done.stdout and "not_a_registry_field" in done.stdout
    assert done.stdout.count("TS2339") == 1                       # event.text on a token event is fine
