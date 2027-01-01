"""
Settings > Artifacts (interface/js/components/artifact_settings.js): a select per capability the owner decides (ask,
connectors), "Ask me for each artifact" by default; a change is a PUT /api/artifact-policy of that one capability and
the answer is drawn again; the section is in the owner's Settings.
"""

from __future__ import annotations

from tests.interface.test_review_interface import JS, needs_node, run_node


@needs_node
def test_the_two_choices_are_shown_and_a_change_is_saved():
    out = run_node("""
const { renderArtifactSettings } = await import("__JS__/components/artifact_settings.js");
const calls = [];
let state = { ask: "ask", connectors: "ask", choices: ["ask", "never"] };
const client = { request: async (url, options) => {
  calls.push([options?.method || "GET", url, options?.body || null]);
  if (options?.method === "PUT") state = { ...state, ...options.body };
  return state;
} };
const body = document.createElement("div");
await renderArtifactSettings(body, client);
const selects = () => walk(body).filter((n) => n.tagName === "SELECT");
const first = selects().map((s) => [s.attrs["aria-label"], walk(s).filter((o) => o.tagName === "OPTION").map((o) => [o.attrs.value ?? o.value, "selected" in o.attrs])]);
selects()[1].value = "never";
selects()[1].dispatchEvent({ type: "change" });
await tick(); await tick();
console.log(JSON.stringify({ calls, first, after: selects().map((s) => walk(s).filter((o) => "selected" in o.attrs).map((o) => o.attrs.value ?? o.value)[0]) }));
""")
    assert out["first"] == [["Pages that ask CarlEgid", [["ask", True], ["never", False]]],
                            ["Pages that read your connectors", [["ask", True], ["never", False]]]]
    assert out["calls"] == [["GET", "/api/artifact-policy", None], ["GET", "/api/artifact-grants", None],
                            ["PUT", "/api/artifact-policy", {"connectors": "never"}]]
    assert out["after"] == ["ask", "never"]


def test_the_section_is_in_the_owners_settings():
    panel = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    sections = (JS / "components" / "settings_integrations.js").read_text(encoding="utf-8")
    assert "if (owner) renderIntegrationSections(body, this.client, on);" in panel   # the owner's sections only
    assert "[null, renderArtifactSettings]," in sections
