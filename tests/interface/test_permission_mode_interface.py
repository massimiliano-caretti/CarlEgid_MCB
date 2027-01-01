"""
The chat's permission mode in the web interface (interface/js/components/permission_mode.js; T15): one selector in
place of "Plan first" and "Approve everything", Shift+Tab in the message box cycles it, a network user only has Ask
and Plan first, a chat reopened in accept_edits comes back in it (approve everything never does), the turn sends
permission_mode; the permission dialog shows the guardian's line (T16) and nothing when the guardian is off.
"""

from __future__ import annotations

import shutil
import subprocess

from tests.interface.test_review_interface import JS, needs_node, run_node


@needs_node
def test_modes_cycle_with_shift_tab_and_a_network_user_has_ask_and_plan_only():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const M = await import("__JS__/components/permission_mode.js");
appState.set({ config: { access: { owner: true } } });
const seen = [];
const keys = [];
for (let i = 0; i < 4; i++) {
  const event = { key: "Tab", shiftKey: true, ctrlKey: false, altKey: false, metaKey: false, prevented: false,
    preventDefault() { this.prevented = true; } };
  keys.push(M.handleModeShortcut(event) && event.prevented);
  seen.push(M.modeOf());
}
const plainTab = M.handleModeShortcut({ key: "Tab", shiftKey: false, preventDefault() {} });
const prefs = appState.get("preferences");
M.setMode("full");
const fullPrefs = { plan: appState.get("preferences").planMode, full: appState.get("preferences").fullAccess,
  edits: appState.get("preferences").acceptEdits };
M.setMode("ask");
appState.set({ config: { access: { owner: false } } });
const network = M.availableModes().map((m) => m.value);
const networkNext = [M.nextMode("ask"), M.nextMode("plan")];
console.log(JSON.stringify({ seen, keys, plainTab, fullPrefs, network, networkNext,
  toasts: document.getElementById("toast-layer").textContent }));
""")
    assert out["seen"] == ["accept_edits", "plan", "full", "ask"] and out["keys"] == [True] * 4
    assert out["plainTab"] is False
    assert out["fullPrefs"] == {"plan": False, "full": True, "edits": False}
    assert out["network"] == ["ask", "plan"] and out["networkNext"] == ["plan", "ask"]
    assert "Permission mode: Accept edits" in out["toasts"]


@needs_node
def test_the_selector_the_chip_and_the_chats_remembered_mode():
    out = run_node("""
const { appState } = await import("__JS__/state/app_state.js");
const M = await import("__JS__/components/permission_mode.js");
appState.set({ config: { access: { owner: true } } });
const select = M.modeSelect();
const options = walk(select).filter((n) => n.tagName === "OPTION").map((o) => o.attrs.value ?? o.value);
select.value = "accept_edits";
select.dispatchEvent({ type: "change" });
const afterSelect = M.modeOf();
const chip = M.modeChip();
const chipShown = { hidden: chip.hidden, text: chip.textContent };
chip.click();
const afterChip = M.modeOf();
M.setMode("ask");
const chipAtAsk = M.modeChip().hidden;
// A chat reopened: plan first and accept edits come back, approve everything never
M.setMode(M.conversationMode({ plan_mode: false, permission_mode: "accept_edits" }));
const reopened = M.modeOf();
M.setMode(M.conversationMode({ plan_mode: false, permission_mode: "full" }));
const neverFull = M.modeOf();
// A new chat that its profile starts in accept edits: adopted only when the user chose nothing else
M.adoptStartingMode({ plan_mode: false, permission_mode: "accept_edits" });
const adopted = M.modeOf();
M.setMode("full");
M.adoptStartingMode({ plan_mode: false, permission_mode: "accept_edits" });
const keptFull = M.modeOf();
console.log(JSON.stringify({ options, afterSelect, chipShown, afterChip, chipAtAsk, reopened, neverFull, adopted, keptFull }));
""")
    assert out["options"] == ["ask", "accept_edits", "plan", "full"]
    assert out["afterSelect"] == "accept_edits"
    assert out["chipShown"] == {"hidden": False, "text": "Accept edits"} and out["afterChip"] == "plan"
    assert out["chipAtAsk"] is True
    assert out["reopened"] == "accept_edits" and out["neverFull"] == "ask"
    assert out["adopted"] == "accept_edits" and out["keptFull"] == "full"


@needs_node
def test_the_permission_dialog_shows_the_guardians_line_only_when_there_is_one():
    out = run_node("""
const { renderGuardian } = await import("__JS__/components/permission_dialog.js");
const line = renderGuardian({ risk: "high", text: "High risk: it installs programs or libraries.",
  text_key: "High risk: it installs programs or libraries.", text_params: {},
  note: "Assessed from the action's impact.", note_key: "Assessed from the action's impact.", note_params: {} });
console.log(JSON.stringify({ off: renderGuardian(undefined), empty: renderGuardian({ risk: "low", text: "" }),
  text: line.textContent, cls: line.className }));
""")
    assert out["off"] is None and out["empty"] is None
    assert "Guardian · High risk" in out["text"] and "installs programs" in out["text"] and "impact" in out["text"]
    assert "guardian-high" in out["cls"]


def test_the_turn_sends_the_mode_and_the_old_switches_are_gone_from_the_toolbar():
    if shutil.which("node"):
        for name in ("components/permission_mode.js", "components/toolbar.js", "components/composer.js",
                     "components/permission_dialog.js", "chat_controller.js", "chat_events.js"):
            result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
            assert result.returncode == 0, (name, result.stderr)
    controller = (JS / "chat_controller.js").read_text(encoding="utf-8")
    assert "permission_mode: modeOf(preferences)" in controller
    toolbar = (JS / "components" / "toolbar.js").read_text(encoding="utf-8")
    assert 'key: "fullAccess"' not in toolbar and 'key: "planMode"' not in toolbar and "modeSelect(owner)" in toolbar
    composer = (JS / "components" / "composer.js").read_text(encoding="utf-8")
    assert "handleModeShortcut(event)" in composer and "modeChip()" in composer
