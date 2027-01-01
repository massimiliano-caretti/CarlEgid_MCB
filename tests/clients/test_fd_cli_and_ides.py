"""
Wave 2 (F-D): terminal client and IDE plugins.

  - a settings.yaml with a non-numeric engine_port is reported with a clear error (no ValueError traceback);
  - the CLI configuration (it can hold a session token) is created private from the start, never world-readable
    for a moment;
  - JetBrains: the permission request id is URL-encoded before it becomes part of the POST path.
"""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import os
import stat
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CLI_DIR = PROJECT_ROOT / "integrations" / "cli"
sys.path.insert(0, str(CLI_DIR))

from carlegid_cli import app, client as client_module  # noqa: E402


def test_non_numeric_engine_port_is_a_clear_error(tmp_path):
    settings = tmp_path / "settings.yaml"
    settings.write_text("server:\n  engine_port: eighty\n", encoding="utf-8")
    with pytest.raises(client_module.EngineError) as caught:
        client_module.engine_url_from_settings(settings)
    assert "engine_port" in caught.value.detail and "eighty" in caught.value.detail


def test_cli_main_reports_the_bad_port_instead_of_a_traceback(tmp_path, monkeypatch):
    settings = tmp_path / "settings.yaml"
    settings.write_text("server:\n  engine_port: eighty\n", encoding="utf-8")
    monkeypatch.setenv("CARLEGID_CONFIG", str(settings))
    monkeypatch.delenv("CARLEGID_ENGINE_URL", raising=False)
    monkeypatch.setattr(client_module, "CLI_CONFIG", tmp_path / "missing" / "cli.json")
    stderr = io.StringIO()
    code = app.main(["ask", "hello"], stdin=io.StringIO(""), stdout=io.StringIO(), stderr=stderr, prompter=None)
    assert code == app.EXIT_ERROR
    assert "engine_port" in stderr.getvalue()


@pytest.mark.skipif(os.name != "posix", reason="POSIX permissions")
def test_cli_config_is_created_private(tmp_path, monkeypatch):
    target = tmp_path / "carlegid" / "cli.json"
    monkeypatch.setattr(client_module, "CLI_CONFIG", target)
    modes = []
    real_open = os.open

    def spy_open(path, flags, mode=0o777, *args, **kwargs):
        if Path(path) == target or str(path).startswith(str(target.parent)):
            modes.append(mode)
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", spy_open)
    old_umask = os.umask(0o022)
    try:
        client_module.save_cli_config({"token": "secret"})
    finally:
        os.umask(old_umask)
    assert modes and all(mode & 0o077 == 0 for mode in modes), modes
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert client_module.load_cli_config() == {"token": "secret"}


def test_existing_cli_config_is_made_private_and_overwritten(tmp_path, monkeypatch):
    target = tmp_path / "cli.json"
    target.write_text('{"old": 1, "much": "longer content than the new one"}', encoding="utf-8")
    target.chmod(0o644)
    monkeypatch.setattr(client_module, "CLI_CONFIG", target)
    client_module.save_cli_config({"token": "t"})
    assert client_module.load_cli_config() == {"token": "t"}
    if os.name == "posix":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600


def test_jetbrains_decide_encodes_the_request_id():
    source = (PROJECT_ROOT / "integrations" / "jetbrains-carlegid" / "src" / "main" / "kotlin" / "dev" / "carlegid"
              / "jetbrains" / "core" / "CarlEgidProject.kt").read_text(encoding="utf-8")
    body = source[source.index("fun decide(requestId: String"):]
    body = body[:body.index("\n    }\n")]
    assert '"/api/permissions/$requestId"' not in body
    assert "URLEncoder.encode(requestId" in body


BROWSER_PANEL = PROJECT_ROOT / "integrations" / "browser-carlegid" / "panel.js"

# panel.js in a vm context: generic elements, a CarlEgid API whose settings load when the test says so
PANEL_HARNESS = r"""
const vm = require("vm");
const fs = require("fs");
const element = () => {
  const node = { classList: { add() {}, remove() {}, toggle() {} }, children: [], dataset: {}, style: {},
    append(...c) { this.children.push(...c); }, insertBefore(c) { this.children.push(c); }, remove() {},
    addEventListener() {}, querySelectorAll: () => [], querySelector: () => null, replaceChildren() {}, focus() {},
    textContent: "", value: "", disabled: false, scrollHeight: 0, scrollTop: 0 };
  return node;
};
const nodes = {};
const settingsWaits = [];
let streams = 0;
const G = {
  api: { i18n: { getUILanguage: () => "en" }, runtime: {}, storage: { onChanged: { addListener() {} } }, windows: {} },
  message: (key) => key, localizePage() {},
  loadSettings: () => new Promise((resolve) => settingsWaits.push(resolve)),
  engineFetch: async () => { streams += 1; return {}; }, readEvents: async () => {},
};
const context = {
  CarlEgid: G, document: { getElementById: (id) => (nodes[id] ||= element()), createElement: () => element() },
  requestAnimationFrame: (f) => f(), renderMarkdown: (t) => t, AbortController, URLSearchParams,
  location: { search: "" }, window: { addEventListener() {} }, CSS: { escape: (s) => s }, console,
};
context.globalThis = context;
vm.createContext(context);
// panel.html loads page_content.js (CarlEgidPage.buildAskBody) before panel.js
vm.runInContext(fs.readFileSync(process.argv[2], "utf8"), context);
vm.runInContext(fs.readFileSync(process.argv[1], "utf8"), context);
(async () => {
  const first = vm.runInContext("send({ action: 'explain', text: 'a' })", context);
  const second = vm.runInContext("send({ action: 'explain', text: 'b' })", context);
  const busyStatus = nodes.status ? nodes.status.textContent : "";
  // settingsWaits[0] is start(); then one load per send that got past the busy check
  settingsWaits.slice(1).forEach((resolve) => resolve({ language: "auto" }));
  await new Promise((r) => setTimeout(r, 10));
  settingsWaits.slice(1).forEach((resolve) => resolve({ language: "auto" }));
  await Promise.all([first, second]);
  console.log(JSON.stringify({ streams, loads: settingsWaits.length - 1, status: busyStatus }));
})();
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not available")
def test_browser_panel_two_quick_sends_start_one_stream():
    result = subprocess.run(["node", "-e", PANEL_HARNESS, str(BROWSER_PANEL), str(BROWSER_PANEL.with_name("page_content.js"))], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["streams"] == 1 and out["loads"] == 1
    assert out["status"] == "panelBusy"
