"""
A63-17 in the interface (node with the small fake DOM of test_review_interface.py): Settings' "App window capture"
section (components/desktop_capture_settings.js, GET /api/system/desktop-capture):

  - the two switches as words (on / off), this computer's system and session;
  - one row per part (window picture, text of the app, background input) with its state as data-status, a pill and
    the plain reason; icons hidden from screen readers;
  - on macOS / Windows every part says "not verified on this system" and a note says the existing controls stay;
  - an error of the request is shown in the section; Settings mounts the section for the owner only, loaded when it
    opens, and the chat composer is not touched;
  - every new or changed script parses.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.interface.test_review_interface import JS, needs_node, run_node  # noqa: E402

CHANGED_JS = ["components/desktop_capture_settings.js", "components/settings_panel.js"]

SCRIPT = """
const { renderDesktopCaptureSettings } = await import("__JS__/components/desktop_capture_settings.js");
const part = (status, detail, backend = "") => ({ status, detail, backend });
const linux = { system: "Linux", session: "wayland", verified: true, capture: true, background: false,
  image: part("unavailable", "Wayland: no single window"), text: part("available", "AT-SPI"),
  background_input: part("available", "the element's own action") };
const mac = { system: "macOS", session: "", verified: false, capture: false, background: false,
  image: part("not_verified", "not verified"), text: part("not_verified", "not verified"),
  background_input: part("not_verified", "not verified") };
const shown = async (answer) => {
  const place = document.createElement("div");
  renderDesktopCaptureSettings(place, { request: async () => { if (answer instanceof Error) throw answer; return answer; } });
  await tick(); await tick();
  return place;
};
const here = await shown(linux);
const view = here.children[2].children[0];
const switches = view.children[0].children;
const parts = view.children[2].children;
const other = (await shown(mac)).children[2].children[0];
const failed = (await shown(new Error("owner only"))).children[2];
console.log(JSON.stringify({
  title: here.children[0].textContent, busy: here.children[2].getAttribute("aria-busy"),
  switches: switches.map((n) => [n.textContent, n.getAttribute("data-on")]),
  system: view.children[1].textContent, label: view.children[2].getAttribute("aria-label"),
  parts: parts.map((n) => [n.getAttribute("data-status"), n.textContent]),
  iconHidden: parts[0].children[1].children[0].getAttribute("aria-hidden"),
  noteHere: view.children.some((n) => n._cls.has("desktop-capture-note")),
  otherParts: other.children[2].children.map((n) => n.getAttribute("data-status")),
  otherNote: other.children.filter((n) => n._cls.has("desktop-capture-note")).map((n) => n.textContent),
  failed: failed.children[0].textContent,
}));
"""


def test_javascript_syntax():
    for name in CHANGED_JS:
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)


def test_settings_mounts_the_section_for_the_owner_and_leaves_the_composer_alone():
    settings = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert ('if (owner) mountLater(body, "div.desktop-capture-settings", () => import("./desktop_capture_settings.js")'
            in settings)
    for name in ("composer.js", "window_capture.js"):
        assert "desktop-capture" not in (JS / "components" / name).read_text(encoding="utf-8")


@needs_node
def test_the_section_says_what_this_computer_offers():
    out = run_node(SCRIPT)
    assert out["title"] == "App window capture" and out["busy"] is None
    assert out["switches"] == [["Capture of a chosen windowon", "true"], ["Background input on its elementsoff", "false"]]
    assert out["system"] == "This computer: Linux · wayland" and out["label"] == "What this computer offers"
    assert out["parts"] == [["unavailable", "Window picture–not available hereWayland: no single window"],
                            ["available", "Text of the app✓available hereAT-SPI"],
                            ["available", "Background input✓available herethe element's own action"]]
    assert out["iconHidden"] == "true" and out["noteHere"] is False
    assert out["otherParts"] == ["not_verified"] * 3
    assert out["otherNote"] == ["Not verified on this system: the existing screenshot, click and typing controls "
                                "stay as they are."]
    assert out["failed"] == "owner only"
