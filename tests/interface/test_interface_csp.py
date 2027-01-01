"""
Security review gap #3 (2026-11-28): the interface pages carry a strict script policy (interface/serve_interface.py
page_policy): scripts only from this server plus the exact inline scripts of the page by their SHA-256, no plugins,
no <base> or form elsewhere, never framed. In headless Chrome the real index.html loads with no violation (its inline
first-paint script runs), while a script injected into a page is refused.
"""

from __future__ import annotations

import base64
import hashlib
import html
import shutil
import subprocess
import sys
import threading
from functools import partial
from pathlib import Path

import pytest

INTERFACE = Path(__file__).resolve().parents[2] / "interface"
sys.path.insert(0, str(INTERFACE))
import serve_interface as si  # noqa: E402

CHROME = next((shutil.which(n) for n in ("google-chrome", "chromium", "chromium-browser") if shutil.which(n)), None)


def test_the_policy_names_each_inline_script_and_nothing_else():
    body = (b'<script>var a = 1;</script><script src="x.js"></script>'
            b'<script type="application/json" id="m">{"a": 1}</script><script type="module">import "./y.js";</script>')
    policy = si.page_policy(body)
    one = base64.b64encode(hashlib.sha256(b"var a = 1;").digest()).decode()
    module = base64.b64encode(hashlib.sha256(b'import "./y.js";').digest()).decode()
    assert policy.startswith(f"script-src 'self' 'sha256-{one}' 'sha256-{module}';")
    assert "object-src 'none'" in policy and "frame-ancestors 'none'" in policy and "base-uri 'self'" in policy
    assert si.page_policy(b"<p>no script</p>") == f"script-src 'self'; {si.BASE_POLICY}"


def _serve(folder: Path, monkeypatch):
    monkeypatch.setattr(si, "INTERFACE_DIR", folder)          # the handler serves this folder instead
    handler = partial(si.InterfaceRequestHandler, engine_port=8780, scheme="http")
    server = si.InterfaceServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _chrome(url: str, profile: Path) -> subprocess.CompletedProcess:
    return subprocess.run([CHROME, "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={profile}",
                           "--enable-logging=stderr", "--v=0", "--virtual-time-budget=8000", "--dump-dom", url],
                          capture_output=True, text=True, timeout=120)


@pytest.mark.skipif(CHROME is None, reason="Chrome/Chromium not installed")
def test_the_real_page_runs_and_an_injected_script_does_not(tmp_path, monkeypatch):
    server = si.InterfaceServer(("127.0.0.1", 0), partial(si.InterfaceRequestHandler, engine_port=8780, scheme="http"))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        real = _chrome(f"http://127.0.0.1:{server.server_address[1]}/", tmp_path / "p1")
    finally:
        server.shutdown()
    assert not [line for line in real.stderr.splitlines() if "Content Security Policy" in line], real.stderr[-1500:]
    assert "data-scheme=" in real.stdout.split(">", 2)[1] or "data-scheme=" in real.stdout[:400]   # first-paint script ran

    (tmp_path / "site").mkdir()
    (tmp_path / "site" / "page.html").write_text(
        '<!doctype html><html><body><pre id="out">untouched</pre>'
        '<script>document.getElementById("out").textContent = "allowed";</script>'
        '<img src="x" onerror="document.getElementById(\'out\').textContent = \'injected\'"></body></html>')
    page_server = _serve(tmp_path / "site", monkeypatch)
    try:
        result = _chrome(f"http://127.0.0.1:{page_server.server_address[1]}/page.html", tmp_path / "p2")
    finally:
        page_server.shutdown()
    shown = html.unescape(result.stdout.split('<pre id="out">', 1)[1].split("</pre>", 1)[0])
    assert shown == "allowed", shown                          # its own hashed script ran, the inline handler did not
