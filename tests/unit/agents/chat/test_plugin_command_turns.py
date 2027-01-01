"""
An installed plugin through the real ChatRunner (engine/storage/plugins/, engine/integrations/plugins/):
  - "/tools:review the parser" runs the plugin's command (its request is the turn's note) and the next plain turn
    works without it;
  - the plugin's UserPromptSubmit hook does not run in either turn before the owner approves its hooks; once
    approved it runs (reading its own folder through CLAUDE_PLUGIN_ROOT) and its context reaches the model, in two
    turns again.
"""

from __future__ import annotations

import json

from engine.integrations.plugins import installing
from engine.storage.plugins.registry import PluginRegistry
from tests.unit.agents.chat.test_hooks_and_commands_turns import project_with, text_of, turns
from tests.unit.integrations.test_plugin_format import make_plugin, write
from tests.unit.integrations.test_plugin_install import FakeTrash

CONTEXT = "Plugin context: the team reviews in pairs."


def install_plugin(services, tmp_path) -> PluginRegistry:
    hooks = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": 'cat "${CLAUDE_PLUGIN_ROOT}/context.json"'}]}]}
    source = make_plugin(tmp_path / "src", hooks=hooks)
    write(source / "context.json", json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit",
                                                                      "additionalContext": CONTEXT}}))
    data_dir = services.settings.paths.data_dir
    folder, origin = installing.stage(services.settings, data_dir, "folder", str(source))
    previews = installing.PluginPreviews()
    shown = installing.staged_preview(folder, PluginRegistry(data_dir))
    pending = previews.take(previews.add("owner", folder, origin, shown), "owner")
    registry = PluginRegistry(data_dir)
    installing.install(registry, pending, shown["digest"], FakeTrash(tmp_path / "trash"))
    return registry


def test_a_plugin_command_over_two_turns_and_its_hook_only_after_consent(services, tmp_path):
    registry = install_plugin(services, tmp_path)
    project = project_with(tmp_path)
    (first, requests_1), (second, requests_2) = turns(services, project, [("/tools:review the parser", []),
                                                                          ("Thanks.", [])])
    assert first[-1]["type"] == "done" and second[-1]["type"] == "done"
    note = text_of(requests_1[0])
    assert "ran the command /tools:review" in note and "Review the parser carefully." in note
    assert "ran the command" not in text_of(requests_2[0]).split("Thanks.")[-1]
    assert CONTEXT not in note and CONTEXT not in text_of(requests_2[0])  # the hook did not run: not approved
    installing.set_consent(registry, "tools", "hooks", installing.rows(registry)[0]["digest"], True)
    (third, requests_3), (fourth, requests_4) = turns(services, project, [("Review again.", []), ("Once more.", [])])
    assert third[-1]["type"] == "done" and fourth[-1]["type"] == "done"
    assert f"Context from a project hook: {CONTEXT}" in text_of(requests_3[0])
    assert f"Context from a project hook: {CONTEXT}" in text_of(requests_4[0])
