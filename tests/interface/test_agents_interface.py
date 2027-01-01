"""
I12 in the web interface, driven in node with the fake DOM of tests/interface/test_slash_menu.py:

  - "@" at the start of the box opens the custom agents (the same menu class with prefix "@"); choosing one writes
    "@name " in the box; "@name text", "me@mail" and "/" are not agent menus;
  - saved prompts: the {{variables}} form helpers match the engine's rule, "/name" entries never shadow a built-in;
  - the scripts parse and the wiring exists (composer, main.js, slash commands, client, assistant editor).
"""

from __future__ import annotations

import subprocess

from tests.interface.test_slash_menu import FAKE_DOM, JS, needs_node, run_node

SCRIPT = FAKE_DOM + """
const { SlashMenu, parseMentionInput } = await import("__JS__/components/slash_menu.js");
const { promptVariables, fillPrompt, promptCommands, agentMentions } = await import("__JS__/components/library_panel.js");
const results = {};
results.parse = ["@", "@rev", "@rev text", "me@mail", "/", "@a_b-c"].map((value) => parseMentionInput(value));
const written = [];
const agents = agentMentions([{ name: "reviewer", label: "Reviewer", description: "finds bugs", emoji: "🔎" },
  { name: "writer", label: "Writer", description: "" }], (text) => written.push(text));
const textarea = new FakeNode("textarea"); textarea.value = "";
const container = new FakeNode("div");
const menu = new SlashMenu({ textarea, container, prefix: "@", parse: parseMentionInput, commands: () => agents });
const shown = () => byClass(menu.root, "slash-item").map((n) => n.children[0].textContent);
textarea.value = "@"; menu.refresh();
results.all = shown();
textarea.value = "@re"; menu.refresh();
results.filtered = shown();
results.consumed = menu.handleKeydown(key("Enter"));
results.written = written;
textarea.value = "@reviewer fix this"; menu.refresh();
results.closedAfterText = menu.open;
results.descriptions = agents.map((a) => a.description);
results.variables = promptVariables("Review {{file}} for {{ focus|security }} and {{file}}");
results.filled = fillPrompt("Review {{file}} for {{ focus|security }}", { file: "a.py" });
results.missing = fillPrompt("Review {{file}}", {});
const opened = [];
results.commands = promptCommands([{ name: "help", text: "x" }, { name: "bug", title: "Bug report", text: "Bug in {{file}}" }],
  ["help", "new"], (prompt) => opened.push(prompt.name)).map((c) => [c.id, c.label, c.description]);
promptCommands([{ name: "bug", text: "x" }], [], (prompt) => opened.push(prompt.name))[0].run();
results.opened = opened;
console.log(JSON.stringify(results));
"""


@needs_node
def test_agent_menu_and_prompt_helpers():
    out = run_node(SCRIPT)
    assert out["parse"] == [{"name": "", "argument": None}, {"name": "rev", "argument": None}, None, None, None,
                            {"name": "a_b-c", "argument": None}]
    assert out["all"] == ["@reviewer", "@writer"] and out["filtered"] == ["@reviewer"]
    assert out["consumed"] is True and out["written"] == ["@reviewer "]
    assert out["closedAfterText"] is False
    assert out["descriptions"] == ["🔎 finds bugs", "Writer"]
    assert out["variables"] == [{"name": "file", "default": "", "required": True},
                                {"name": "focus", "default": "security", "required": False}]
    assert out["filled"] == {"text": "Review a.py for security"} and out["missing"] == {"missing": ["file"]}
    assert out["commands"] == [["bug", "Bug report", "Bug report"]]          # "/help" stays the built-in command
    assert out["opened"] == ["bug"]


@needs_node
def test_scripts_parse_and_are_wired():
    for name in ("components/library_panel.js", "components/slash_menu.js", "components/slash_commands.js",
                 "components/composer.js", "components/settings_panel.js", "api/engine_client.js", "main.js",
                 "state/app_state.js"):
        result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, (name, result.stderr)
    composer = (JS / "components" / "composer.js").read_text(encoding="utf-8")
    assert "parse: parseMentionInput" in composer and "this.mentionMenu.handleKeydown(event)" in composer
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "agents: () => allAgentMentions(" in main and "library: libraryPanel" in main
    assert 'appState.on("currentConversationId", refreshLibrary)' in main
    commands = (JS / "components" / "slash_commands.js").read_text(encoding="utf-8")
    assert 'id: "library"' in commands and "promptCommands(" in commands
    client = (JS / "api" / "engine_client.js").read_text(encoding="utf-8")
    for route in ("/api/agents", "/api/prompts", "/api/recipes/validate", "/api/recipes/start"):
        assert route in client, route
    settings = (JS / "components" / "settings_panel.js").read_text(encoding="utf-8")
    assert "collection: collection.value, verification: verification.value" in settings


DOMAIN_SCRIPT = FAKE_DOM + """
const { SlashMenu, parseMentionInput } = await import("__JS__/components/slash_menu.js");
const { agentMentions, domainAgentMentions } = await import("__JS__/components/library_panel.js");
const written = [];
const custom = [{ name: "reviewer", label: "Reviewer", description: "finds bugs" }, { name: "physics", label: "My physics" }];
const domain = [{ name: "astronomy", label: "Astronomy", description: "astronomical geography" },
  { name: "physics", label: "Physics", description: "physics expert" }, { name: "biology", label: "Biology" }];
const entries = agentMentions(custom, (text) => written.push(text))
  .concat(domainAgentMentions(domain, custom, (text) => written.push(text)));
const textarea = new FakeNode("textarea"); textarea.value = "";
const menu = new SlashMenu({ textarea, container: new FakeNode("div"), prefix: "@", parse: parseMentionInput,
  commands: () => entries });
const shown = () => byClass(menu.root, "slash-item").map((n) => n.children[0].textContent);
const results = {};
textarea.value = "@"; menu.refresh();
results.all = shown();
textarea.value = "@astr"; menu.refresh();
results.filtered = shown();
results.consumed = menu.handleKeydown(key("Enter"));
results.written = written;
results.descriptions = domainAgentMentions(domain, custom, () => {}).map((a) => [a.id, a.label, a.description]);
results.none = domainAgentMentions(undefined, undefined, () => {}).length;
console.log(JSON.stringify(results));
"""


@needs_node
def test_at_menu_lists_the_domain_agents_after_the_custom_ones():
    """Audit 2026-10-14: the "@" menu offers CarlEgid's domain agents too (the list the engine gives this user), after
    the custom agents; a custom agent with the same name wins; choosing one writes "@name " in the box."""
    out = run_node(DOMAIN_SCRIPT)
    assert out["all"] == ["@reviewer", "@physics", "@astronomy", "@biology"]
    assert out["filtered"] == ["@astronomy"] and out["consumed"] is True and out["written"] == ["@astronomy "]
    assert out["descriptions"] == [["astronomy", "Astronomy", "Domain agent · Astronomy: astronomical geography"],
                                   ["biology", "Biology", "Domain agent · Biology"]]
    assert out["none"] == 0
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "allAgentMentions(appState, (text) => composer.setText(text))" in main       # custom, domain, roles
    assert "domainAgents: data.domain_agents || []" in main
    panel = (JS / "components" / "library_panel.js").read_text(encoding="utf-8")
    assert "domainAgentMentions(state.get(\"domainAgents\"), custom, setText)" in panel


ROLES_SCRIPT = FAKE_DOM + """
const { allAgentMentions, roleMentions } = await import("__JS__/components/library_panel.js");
const lists = { agents: [{ name: "tester", label: "My tester" }], domainAgents: [{ name: "physics", label: "Physics" }],
  roleAgents: [{ name: "planner", label: "Planner", description: "plans" }, { name: "tester", label: "Tester" }] };
const state = { get: (key) => lists[key] };
const written = [];
const entries = allAgentMentions(state, (text) => written.push(text));
entries[entries.length - 1].run();
console.log(JSON.stringify({ ids: entries.map((e) => e.id), written,
  described: roleMentions(lists.roleAgents, [], () => {}).map((e) => e.description),
  none: roleMentions(undefined, undefined, () => {}).length }));
"""


@needs_node
def test_at_menu_and_agents_command_list_the_roles_after_the_domain_agents():
    """PC-7.3: the callable roles (GET /api/agents `roles`) come last in the "@" menu; a custom agent of the same name
    wins; /agents offers the same list and writes "@name " in the box."""
    out = run_node(ROLES_SCRIPT)
    assert out["ids"] == ["tester", "physics", "planner"] and out["written"] == ["@planner "]
    assert out["described"] == ["Role · plans", "Role"] and out["none"] == 0
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "roleAgents: data.roles || []" in main
    commands = (JS / "components" / "slash_commands.js").read_text(encoding="utf-8")
    assert '{ id: "agents", label: mark("Agents")' in commands and "composer.setText(`@${name} `)" in commands
