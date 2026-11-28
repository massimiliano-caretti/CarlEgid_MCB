"""
UNS-13: the chat options of the model panel (interface/js/components/chat_options_dialog.js, chat_options_overrides.js)
in node with the fake DOM and engine client of test_artifacts_interface.py:

  - nothing of the dialog loads at start-up (the index's static module graph, the start-up catalog), the model menu
    imports it on demand only;
  - "Preserve reasoning" is a browser preference, off by default, sent with a chat request only when on;
  - a guest / network user sees the switch and no owner part (no request); the owner's editors save a new version,
    go back to default and make a saved version active again, with the exact bodies of the routes;
  - an Ollama model's template: a change that replaces its copy asks before the old copy is removed (only on yes),
    the old copies are listed with their own Remove;
  - top-k sits beside temperature and top-p in the sampling fields, an empty field is not sent.
"""

from __future__ import annotations

import importlib.util
import json
import re
from pathlib import Path

from tests.interface.test_artifacts_interface import needs_node, run_node

ROOT = Path(__file__).resolve().parents[2]
OPTIONS = r"""
const VIEW = { model: "m-chat", source: "ollama", quantization: "Q4_K_M", fine_tuned: "adapter", default_template: "{{ .Prompt }}",
  template_applies: "ollama",
  family_sampling: { enabled: false, family: "qwen", thinking: { temperature: 0.6 }, thinking_source: "card", non_thinking: {},
    non_thinking_source: "", model_own: { top_k: 20 } },
  overrides: { system_prompt: { active: 2, text: "Be brief.", versions: [{ version: 2, saved_at: "2026-11-24", chars: 9 }, { version: 1, saved_at: "2026-11-23", chars: 5 }] },
               chat_template: { active: null, text: "", versions: [] } } };
const { appState } = await import("__JS__/state/app_state.js");
const { openChatOptions } = await import("__JS__/components/chat_options_dialog.js");
const dialogText = () => walk(layer).map((n) => n._text || "").join(" ");
"""


def module_graph():
    spec = importlib.util.spec_from_file_location("serve_interface", ROOT / "interface" / "serve_interface.py")
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    return server.module_graph(ROOT / "interface", "js/main.js")


def test_nothing_of_the_dialog_loads_at_start_up():
    graph = module_graph()
    assert not [name for name in graph if "chat_options_" in name or name.endswith("page_catalog.js")]
    selector = (ROOT / "interface" / "js" / "components" / "model_selector.js").read_text(encoding="utf-8")
    assert re.search(r'import\("\./chat_options_dialog\.js"\)', selector) and "from \"./chat_options" not in selector
    start_up = json.loads((ROOT / "interface" / "i18n" / "it.json").read_text(encoding="utf-8"))
    page = json.loads((ROOT / "interface" / "i18n" / "pages" / "chat_options" / "it.json").read_text(encoding="utf-8"))
    assert page and not set(page) & set(start_up)


def test_preserve_reasoning_is_off_and_sent_only_when_on():
    state = (ROOT / "interface" / "js" / "state" / "app_state.js").read_text(encoding="utf-8")
    assert re.search(r"^\s+preserveReasoning: false,", state, re.M)
    controller = (ROOT / "interface" / "js" / "chat_controller.js").read_text(encoding="utf-8")
    assert "...(preferences.preserveReasoning ? { preserve_reasoning: true } : {})," in controller


@needs_node
def test_a_network_user_sees_the_switch_and_no_owner_part():
    out = run_node(OPTIONS + """
appState.set({ config: { access: { owner: false } } });
const client = fakeClient({});
await openChatOptions(client, "m-chat", [{ name: "m-chat" }]);
const box = walk(layer).find((n) => n.tagName === "input" && n.attrs.type === "checkbox");
box.checked = true; await box.dispatch("change");
console.log(JSON.stringify({ calls: client.calls.length, preserve: appState.get("preferences").preserveReasoning,
  owner: dialogText().includes("Base instructions"), sampling: dialogText().includes("behaviour profiles") }));
""")
    assert out == {"calls": 0, "preserve": True, "owner": False, "sampling": True}


@needs_node
def test_the_owner_saves_goes_back_to_default_and_makes_a_version_active():
    out = run_node(OPTIONS + """
const client = fakeClient({ "/api/models/chat-options/version": { version: 1, text: "Old text." },
  "/api/models/chat-options/restore": { active: null }, "/api/models/chat-options?name=": VIEW, "/api/models/chat-options": { active: 3 } });
await openChatOptions(client, "auto", [{ name: "m-chat" }, { name: "other" }]);
const sections = byClass(layer, "chat-options-section");
const instructions = sections.find((s) => s.textContent.includes("Base instructions"));
const template = sections.find((s) => s.textContent.includes("Chat template"));
const area = walk(instructions).find((n) => n.tagName === "textarea");
const before = area.value;
area.value = "Use metric units.";
await buttonsNamed(instructions, "Save as a new version")[0].click(); await tick();
await buttonsNamed(instructions, "Back to default")[0].click(); await tick();
await buttonsNamed(instructions, "View")[1].click(); await tick();
const viewed = area.value;
await buttonsNamed(instructions, "Make active")[0].click(); await tick();
const writes = client.calls.filter((c) => c.method !== "GET").map((c) => [c.method, c.path, c.body]);
const templateArea = walk(template).find((n) => n.tagName === "textarea");
console.log(JSON.stringify({ first: client.calls[0].path, before, viewed, writes, templateStart: templateArea.value,
  templateReset: "disabled" in buttonsNamed(template, "Back to default")[0].attrs,
  text: dialogText().includes("Quantisation Q4_K_M") && dialogText().includes("Fine-tuned (adapter)") && dialogText().includes("top_k 20") }));
""")
    assert out["first"] == "/api/models/chat-options?name=m-chat"           # "auto": the first model of the list
    assert out["before"] == "Be brief." and out["viewed"] == "Old text."
    assert out["writes"] == [
        ["PUT", "/api/models/chat-options", {"model": "m-chat", "kind": "system_prompt", "text": "Use metric units."}],
        ["POST", "/api/models/chat-options/restore", {"model": "m-chat", "kind": "system_prompt", "version": None}],
        ["POST", "/api/models/chat-options/restore", {"model": "m-chat", "kind": "system_prompt", "version": 1}],
    ]
    assert out["templateStart"] == "{{ .Prompt }}" and out["templateReset"] is True and out["text"]


@needs_node
def test_a_replaced_template_copy_is_removed_only_after_a_yes():
    out = run_node(OPTIONS + """
const view = { ...VIEW, template_copy: { active: "m-chat-carlegid-tpl-2", old: ["m-chat-carlegid-tpl-1"] } };
const client = fakeClient({ "/api/models/chat-options/copy/remove": { model: "m-chat", name: "x" },
  "/api/models/chat-options?name=": view,
  "/api/models/chat-options": { active: 3, template_copy: { copy: "m-chat-carlegid-tpl-3", replaced: "m-chat-carlegid-tpl-2", created: true, error: "" } } });
await openChatOptions(client, "m-chat", [{ name: "m-chat" }]);
const template = () => byClass(layer, "chat-options-section").find((s) => s.textContent.includes("Chat template"));
const listed = [template().textContent.includes("In use: m-chat-carlegid-tpl-2"), buttonsNamed(template(), "Remove").length];
walk(template()).find((n) => n.tagName === "textarea").value = "{{ .Prompt }} ";
buttonsNamed(template(), "Save as a new version")[0].click(); await tick();
const asked = layer.lastElementChild.textContent;
await buttonsNamed(layer.lastElementChild, "Cancel").at(-1).click(); await tick();
const afterNo = client.calls.filter((c) => c.path.endsWith("/copy/remove")).length;
buttonsNamed(template(), "Remove")[0].click(); await tick();
await buttonsNamed(layer.lastElementChild, "Remove").at(-1).click(); await tick();
const removed = client.calls.filter((c) => c.path.endsWith("/copy/remove")).map((c) => c.body);
console.log(JSON.stringify({ listed, asked, afterNo, removed }));
""")
    assert out["listed"] == [True, 1]
    assert "m-chat-carlegid-tpl-2 is the local copy of m-chat" in out["asked"] and "m-chat itself is not touched" in out["asked"]
    assert out["afterNo"] == 0                                              # no: the old copy stays
    assert out["removed"] == [{"model": "m-chat", "name": "m-chat-carlegid-tpl-1"}]


@needs_node
def test_top_k_beside_temperature_and_top_p():
    out = run_node("""
const { samplingFields } = await import("__JS__/components/persona_settings.js");
const fields = samplingFields({ temperature: 0.4, top_k: 30 });
const values = Object.fromEntries(Object.entries(fields.inputs).map(([k, input]) => [k, input.value]));
fields.inputs.top_k.value = "25.6"; fields.inputs.top_p.value = "";
const persona = samplingFields({}, ["temperature", "top_k"]);
console.log(JSON.stringify({ values, read: fields.read(), labels: fields.labels.map((l) => l.textContent.trim()),
  persona: Object.keys(persona.inputs), empty: persona.read() }));
""")
    assert out["values"] == {"temperature": 0.4, "top_p": "", "top_k": 30}
    assert out["read"] == {"temperature": 0.4, "top_k": 26}
    assert out["labels"] == ["Temperature", "Top-p", "Top-k"]
    assert out["persona"] == ["temperature", "top_k"] and out["empty"] == {}
