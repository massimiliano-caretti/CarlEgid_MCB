"""
UX-1: how much the interface shows, measured per features.profile (docs/documenti_di_piano/UX_COMPLEXITY.md for the
proposal it supports). Nothing is changed: the page is read in headless Chromium.

    ~/miniforge3/envs/chatbot_llm/bin/python scripts/dev/ux_complexity.py [--profiles full minimal coding] [--json]

Per profile, in its own process: an isolated engine (scripts/ci/lab_engine.py's configuration with
features.profile set: a temporary data folder, Ollama at a closed port, no live engine, no port opened for it) answers
the page's /api/ calls in-process (FastAPI's TestClient); the interface is served from this checkout on a free
127.0.0.1 port; every other address is refused (8770-8789 above all). A 1366 x 768 window, English, the first
start's one-time steps (the appearance welcome, the model guide) marked as seen, then:

  first_screen   the visible controls in the window (buttons, links, fields, switches, tabs), by region: sidebar,
                 top bar, composer (the chat bar: measured, never changed), the rest
  more_menu      the entries of the sidebar's "More" list (open by default; opened when folded)
  settings       Settings opened in its Expert view (every section): its visible controls, the switches among them
                 (and how many are off), its sections (h3) with the controls of each (the five largest apart)
  settings_simple  the same in the Simple view (UX-1 P3, P4: the essential sections, the long lists folded), the
                 view a new browser on a new install starts in

The counts are what a new person meets; they are not a usability score.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import threading
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INTERFACE = ROOT / "interface"
PROFILES = ("full", "minimal", "coding")
FORBIDDEN_PORTS = range(8770, 8790)
WINDOW = {"width": 1366, "height": 768}
# The first start's one-time steps already seen (tests/interface/first_use_browser.py SEEN): the steady first screen
SEEN = {"appearanceWelcomed": True, "modelGuideShown": True, "genderAsked": True}
CONTROLS = ("button,a[href],input:not([type=hidden]),select,textarea,[role=button],[role=menuitem],[role=switch],"
            "[role=tab]")

MEASURE = """
([selector, region]) => {
  const shown = (e) => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
  const inWindow = (e) => { const r = e.getBoundingClientRect();
    return r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth; };
  const label = (e) => (e.getAttribute("aria-label") || e.title || e.textContent || e.id || e.tagName)
    .trim().slice(0, 60);
  const root = region ? document.querySelector(region) : document;
  if (!root) return null;
  const all = [...root.querySelectorAll(selector)].filter(shown);
  return { all: all.length, window: all.filter(inWindow).map(label) };
}
"""

SETTINGS = """
(selector) => {
  const dialog = [...document.querySelectorAll("dialog[open], .dialog")].pop();
  if (!dialog) return null;
  const body = dialog.querySelector(".dialog-body") || dialog;
  const shown = (e) => { const r = e.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && getComputedStyle(e).visibility !== "hidden"; };
  const controls = [...body.querySelectorAll(selector)].filter(shown);
  const switches = controls.filter((e) => e.matches("input[type=checkbox],[role=switch]"));
  const off = switches.filter((e) => e.matches("input") ? !e.checked : e.getAttribute("aria-checked") !== "true");
  const sections = [...body.querySelectorAll("h3")].filter(shown)
    .map((h) => ({ title: h.textContent.trim(), controls: 0 }));
  let index = -1;
  for (const node of body.querySelectorAll(`h3, ${selector}`)) {
    if (node.tagName === "H3") { if (shown(node)) index += 1; continue; }
    if (index >= 0 && shown(node) && sections[index]) sections[index].controls += 1;
  }
  return { controls: controls.length, switches: switches.length, switches_off: off.length, sections: sections.length,
           largest: [...sections].sort((a, b) => b.controls - a.controls).slice(0, 5), by_section: sections };
}
"""


class _Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


def chromium() -> str | None:
    """The installed headless shell (Playwright's own folder), newest first: nothing is downloaded."""
    found = sorted(Path("~/.cache/ms-playwright").expanduser().glob(
        "chromium_headless_shell-*/chrome-headless-shell-linux64/chrome-headless-shell"), reverse=True)
    return str(found[0]) if found else None


def _engine(profile: str):
    """An isolated engine's app with this profile (scripts/ci/lab_engine.py's configuration, offline)."""
    import os
    import tempfile

    import yaml

    sys.path.insert(0, str(ROOT / "scripts" / "ci"))
    from lab_engine import isolated_config

    folder = Path(tempfile.mkdtemp(prefix="carlegid-ux-"))
    raw = isolated_config(True, folder / "data", {"features.profile": profile})
    (folder / "settings.yaml").write_text(yaml.safe_dump(raw, allow_unicode=True), encoding="utf-8")
    os.environ.update(CARLEGID_CONFIG=str(folder / "settings.yaml"), CARLEGID_SECRETS_KEY_FILE=str(folder / "key"),
                      CARLEGID_REPO_INDEX_DIR=str(folder / "repo-index"), CARLEGID_PROGRAM_AUTODETECT="0")
    os.environ.pop("CARLEGID_LOCAL_CONFIG", None)
    from engine.main import create_app

    return create_app(), folder


def measure(profile: str) -> dict:
    """One profile's numbers (module docstring), in this process."""
    import shutil
    from urllib.parse import urlsplit

    from fastapi.testclient import TestClient
    from playwright.sync_api import sync_playwright

    app, folder = _engine(profile)
    server = ThreadingHTTPServer(("127.0.0.1", 0), partial(_Quiet, directory=str(INTERFACE)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    origin = f"http://127.0.0.1:{server.server_address[1]}"
    refused: list[str] = []
    try:
        with TestClient(app, client=("127.0.0.1", 50000), raise_server_exceptions=False) as client, \
                sync_playwright() as playwright:
            def answer(route):
                request, url = route.request, route.request.url
                parts = urlsplit(url)
                if parts.port in FORBIDDEN_PORTS or not url.startswith(origin):
                    refused.append(f"{parts.hostname}:{parts.port}")
                    return route.abort()
                if parts.path.endswith("runtime-config.json"):
                    return route.fulfill(json={"engine_url": origin})
                if not parts.path.startswith("/api/"):
                    return route.continue_()
                try:
                    found = client.request(request.method, url[len(origin):], content=request.post_data_buffer,
                                           headers={k: v for k, v in request.headers.items() if k.lower() != "host"})
                except Exception as exc:                  # noqa: BLE001 - a route that needs what is off here
                    return route.fulfill(status=502, json={"detail": f"{type(exc).__name__}"})
                return route.fulfill(status=found.status_code, body=found.content,
                                     headers={"content-type": found.headers.get("content-type", "application/json")})

            browser = playwright.chromium.launch(executable_path=chromium())
            page = browser.new_page(viewport=WINDOW, locale="en-US")
            page.add_init_script(f"localStorage.setItem('carlegid.preferences', '{json.dumps(SEEN)}')")
            page.route("**/*", answer)
            page.goto(f"{origin}/index.html")
            page.wait_for_timeout(3000)
            result: dict = {"profile": profile, "features": client.get("/api/config").json().get("features")}
            screen = page.evaluate(MEASURE, [CONTROLS, None])
            regions = {name: page.evaluate(MEASURE, [CONTROLS, selector])
                       for name, selector in (("sidebar", "#sidebar"), ("composer", ".composer-area"),
                                              ("top_bar", ".topbar, header.chat-header, .chat-header"))}
            counted = {name: len((found or {}).get("window") or []) for name, found in regions.items()}
            result["first_screen"] = {"controls": len(screen["window"]), "labels": screen["window"], **counted}
            page.evaluate("() => { const list = document.getElementById('sidebar-more-list');"
                          " if (list && list.hidden) document.getElementById('sidebar-more-toggle')?.click(); }")
            page.wait_for_timeout(300)
            more = page.evaluate(MEASURE, [CONTROLS, "#sidebar-more-list"]) or {}
            result["more_menu"] = {"entries": more.get("all", 0)}
            page.evaluate("() => document.getElementById('open-settings')?.click()")
            page.wait_for_timeout(4000)
            for view, key in (("expert", "settings"), ("simple", "settings_simple")):     # each view, the toggle pressed
                page.evaluate(f"() => document.querySelector('.settings-view-option[data-view={view}]')?.click()")
                page.wait_for_timeout(400)
                result[key] = page.evaluate(SETTINGS, CONTROLS)
            browser.close()
    finally:
        server.shutdown()
        shutil.rmtree(folder, ignore_errors=True)
    result["refused"] = sorted(set(refused))
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--profiles", nargs="*", default=list(PROFILES), choices=PROFILES)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--child", default="", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.child:
        print(json.dumps(measure(args.child)))
        return 0
    if chromium() is None:
        print("no Playwright headless shell in ~/.cache/ms-playwright (nothing is downloaded here)", file=sys.stderr)
        return 1
    results = []
    for profile in args.profiles:                     # one process each: the settings are read once per process
        done = subprocess.run([sys.executable, __file__, "--child", profile], capture_output=True, text=True,
                              cwd=str(ROOT), timeout=600)
        lines = [line for line in done.stdout.splitlines() if line.startswith("{")]
        results.append(json.loads(lines[-1]) if lines else {"profile": profile, "error": done.stderr[-600:]})
    if args.json:
        print(json.dumps(results, indent=1, ensure_ascii=False))
        return 0
    for row in results:
        if "error" in row:
            print(f"{row['profile']}: ERROR {row['error']}")
            continue
        first, settings, simple = row["first_screen"], row["settings"] or {}, row.get("settings_simple") or {}
        print(f"{row['profile']:<8} first screen {first['controls']:>3} controls (sidebar {first['sidebar']}, "
              f"composer {first['composer']}, top bar {first['top_bar']}); More menu {row['more_menu']['entries']}; "
              f"Settings {settings.get('controls')} controls, {settings.get('switches')} switches "
              f"({settings.get('switches_off')} off), {settings.get('sections')} sections"
              f"; Simple {simple.get('controls')} controls, {simple.get('sections')} sections"
              + (f"; refused {', '.join(row['refused'])}" if row["refused"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
