"""
Web interface side of /rename, the new "/" commands, the @file mentions and the fork button, driven in node with the
fake DOM of tests/interface/test_slash_menu.py:

  - "/rename" chosen from the menu starts the box with the chat's current name (initialArgument), Enter renames;
  - the new commands are listed (and in "/help"), owner-only ones hidden for a network user;
  - @file / @folder: what is typed at the caret, the mentions of a message, the token replacement;
  - /context rows and the restore point /rewind uses for a message;
  - wiring: composer resolves the mentions before sending, the fork button, the VS Code hash commands.
"""

from __future__ import annotations

import pytest

from tests.interface.test_slash_menu import FAKE_DOM, JS, PROJECT_ROOT, needs_node, run_node

NEW_COMMANDS = ["rename", "fork", "resume", "rewind", "export", "context", "review", "stats", "status", "doctor",
                "permissions", "hooks"]

SCRIPT = FAKE_DOM + """
globalThis.window = { matchMedia: () => ({ matches: false }), open() {},
  marked: { setOptions() {}, parse: (text) => text },        // utils/markdown.js (imported through chat_links.js)
  DOMPurify: () => ({ addHook() {}, sanitize: (html) => html }) };
delete globalThis.navigator;  // Node 21+ has a read-only one
globalThis.navigator = {};
const { SlashMenu } = await import("__JS__/components/slash_menu.js");
const { appState } = await import("__JS__/state/app_state.js");
const { slashCommands } = await import("__JS__/components/slash_commands.js");
const { fileMentionAt, parseFileMentions, replaceToken } = await import("__JS__/components/file_mentions.js");
const { contextRows, checkpointFrom } = await import("__JS__/components/command_dialogs.js");
const results = {};
const renamed = [];
const controller = { renameConversation: (name) => renamed.push(name), forkFrom: () => {}, openConversation: () => {} };
const context = { controller, composer: {}, modelSelector: { isInstalled: () => false }, panels: { archive: { open() {} } },
  chatModels: () => [], templates: [], client: {}, projectsBar: null };
appState.set({ currentConversationId: "c1", currentConversation: { id: "c1", title: "Budget" }, messages: [],
  config: { access: { owner: true } }, busy: false });
const ids = () => slashCommands(context).filter((c) => !c.available || c.available()).map((c) => c.id);
results.ownerIds = ids();
results.allIds = slashCommands(context).map((c) => c.id);
appState.set({ config: { access: { owner: false } } });
results.networkIds = ids();
appState.set({ config: { access: { owner: true } } });
const textarea = new FakeNode("textarea"); textarea.value = "";
const menu = new SlashMenu({ textarea, container: new FakeNode("div"), commands: () => slashCommands(context) });
textarea.value = "/rename"; menu.refresh();
menu.handleKeydown(key("Enter"));
results.prefilled = textarea.value;
textarea.value = "/rename Kitchen budget"; menu.refresh();
menu.handleKeydown(key("Enter"));
appState.set({ currentConversation: { id: "c1", title: "New chat" } });
textarea.value = "/rename"; menu.refresh();
menu.handleKeydown(key("Enter"));
results.untitled = textarea.value;
results.renamed = renamed;
results.at = [fileMentionAt("look @file:src/ma", 17), fileMentionAt("@folder:\\"my d", 13), fileMentionAt("x @fi", 5),
  fileMentionAt("@fi", 3), fileMentionAt("mail me@example.com", 19), fileMentionAt("x @agent:a", 10)];
results.parsed = parseFileMentions('see @file:a.py, @folder:src and @file:"my notes.md" @file:a.py @problems');
results.replaced = [replaceToken("look @file:ma now", 5, 13, "@file:src/main.py"), replaceToken("x @fi", 2, 5, "@file:")];
results.rows = contextRows({ num_ctx: 1000, total: 600, parts: [{ id: "system", tokens: 250 }, { id: "tools", tokens: 125 }] });
const points = [{ id: 1, created_at: "2026-10-01T10:00:05" }, { id: 2, created_at: "2026-10-01T11:00:05" }];
results.points = [checkpointFrom(points, { created_at: "2026-10-01T10:00:00" })?.id,
  checkpointFrom(points, { created_at: "2026-10-01T10:30:00" })?.id, checkpointFrom(points, { created_at: "2026-10-02T00:00:00" })];
console.log(JSON.stringify(results));
"""


@needs_node
def test_rename_new_commands_mentions_and_helpers():
    out = run_node(SCRIPT)
    for command in NEW_COMMANDS:
        assert command in out["allIds"], command
    assert {"rename", "resume", "export", "context", "review", "stats", "status", "doctor", "permissions",
            "hooks"} <= set(out["ownerIds"])
    for command in ("review", "doctor", "permissions", "hooks"):
        assert command not in out["networkIds"], command               # owner only
    assert {"rename", "context", "status", "export"} <= set(out["networkIds"])
    assert "rewind" not in out["ownerIds"] and "fork" not in out["ownerIds"]    # nothing to rewind / fork in an empty chat
    assert out["prefilled"] == "/rename Budget"
    assert out["untitled"] == "/rename "                                   # an untitled chat starts empty
    assert out["renamed"] == ["Kitchen budget"]
    assert out["at"] == [{"start": 5, "end": 17, "kind": "file", "query": "src/ma"},
                         {"start": 0, "end": 13, "kind": "folder", "query": "my d"},
                         {"start": 2, "end": 5, "kind": None, "query": "fi"}, None, None, None]
    assert out["parsed"] == [{"kind": "file", "value": "a.py"}, {"kind": "folder", "value": "src"},
                             {"kind": "file", "value": "my notes.md"}]
    assert out["replaced"] == [{"text": "look @file:src/main.py now", "caret": 22}, {"text": "x @file:", "caret": 8}]
    assert out["rows"] == [{"id": "system", "label": "System prompt", "tokens": 250, "percent": 25},
                           {"id": "tools", "label": "Tool definitions", "tokens": 125, "percent": 12.5}]
    assert out["points"] == [1, 2, None]


def test_wiring():
    composer = (JS / "components" / "composer.js").read_text(encoding="utf-8")
    assert "new FileMentionMenu(" in composer and "await files.resolve(text)" in composer
    assert "if (this.fileMenu.handleKeydown(event)) return;" in composer
    main = (JS / "main.js").read_text(encoding="utf-8")
    assert "turnContext.onFork" in main and "fileMentions," in main and "HASH_COMMANDS.includes(hashCommand)" in main
    assert "client.mentionSuggestions(" in main and "client.resolveMentions(" in main
    turns = (JS / "components" / "turn_views.js").read_text(encoding="utf-8")
    assert 'actionButton("fork", t("Continue in a new chat from here")' in turns
    controller = (JS / "chat_controller.js").read_text(encoding="utf-8")
    assert "this.client.updateConversation(conversationId, { title })" in controller      # the archive's rename API
    assert "this.client.forkConversation(" in (JS / "chat_message_actions.js").read_text(encoding="utf-8")
    dialogs = (JS / "components" / "command_dialogs.js").read_text(encoding="utf-8")
    assert "client.reviewDiff(" in dialogs and "renderHealthSettings(body, client, { runNow: true })" in dialogs
    # /compact came with the I84 decision: its entry only loads compact_chat.js on demand
    assert 'import("./compact_chat.js")' in (JS / "components" / "slash_commands.js").read_text(encoding="utf-8")
    assert (PROJECT_ROOT / "interface" / "js" / "utils" / "icons.js").read_text(encoding="utf-8").count("fork:") == 1


@needs_node
@pytest.mark.parametrize("name", ["components/file_mentions.js", "components/command_dialogs.js", "components/composer.js",
                                  "components/slash_commands.js", "components/slash_menu.js", "components/turn_views.js",
                                  "components/health_settings.js", "chat_controller.js", "chat_message_actions.js", "main.js", "api/engine_client.js"])
def test_changed_scripts_parse(name):
    import subprocess

    result = subprocess.run(["node", "--check", str(JS / name)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
