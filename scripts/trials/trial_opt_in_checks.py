"""
Trial cpu-opt-in-checks (CPU lane): the opt-in switches of the CPU lane that can be exercised here for free are run,
not assumed. Each switch has its focused test modules (fakes for what lies outside this computer) and, where none
existed, a live check in tests/integration/trials_live: test_live_opt_in.py (account_required, the browser
extension's computer access, the agent bridge's edits, in the real app in-process) and test_live_webhooks.py (signed
webhooks to a real loopback receiver on 127.0.0.1:8790-8796). One pytest run, about 3 minutes, capped at 10.

Every verdict is "keep_off": an opt-in switch stays the owner's choice whatever its check says; the check is written as
its result ("live check passed" or "live check FAILED: <tests>"), and a failed check fails the trial.
What it cannot show: the outside services themselves (a forge, an OAuth client, VS Code, a phone), real use.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import standins  # noqa: E402
import trial_common as common  # noqa: E402

TRIAL = "cpu-opt-in-checks"
LIVE = "tests/integration/trials_live"
WIKI = "tests/unit/assistant/llm_wiki"
FORGE = "tests/unit/integrations/forge"
PERMISSIONS = "tests/unit/security/permissions"

# switch -> its test files (each judged as a whole module: "<stem>::*") or single tests ("<file>::<test name>")
TESTS: dict[str, tuple[str, ...]] = {
    "server.account_required": (f"{LIVE}/test_live_opt_in.py::test_account_required",),
    "server.chat_messaging_tools": ("tests/unit/agents/chat/test_multichat_chat_links.py",),
    "server.chat_messaging_wake": ("tests/unit/agents/chat/test_chat_links_wake.py",),
    "server.single_address": ("tests/interface/test_single_address.py",),
    "agent.forge_bot": (f"{FORGE}/test_forge_bot.py",),
    "agent.background_wake_network_users": ("tests/unit/agents/chat/test_background_wake.py",),
    "agent.ultra_effort": ("tests/unit/agents/workflows/test_workflow_turns.py",),
    "agent.permission_guardian": (f"{PERMISSIONS}/test_guardian.py",),
    "agent.auto_mode": (f"{PERMISSIONS}/test_permission_modes.py",),
    "agent.action_risk": (f"{PERMISSIONS}/test_guardian_action_risk.py",
                          "tests/unit/security/action_risk/test_labelled_actions.py"),
    "model3d.open_viewer": ("tests/unit/formats/mesh3d/test_viewer3d_wall_house.py",),
    "coding_harnesses.enabled": ("tests/unit/coding/harnesses/test_harnesses.py",
                                 "tests/unit/coding/harnesses/test_harness_safety.py"),
    "agent_bridge.allow_edits": (f"{LIVE}/test_live_opt_in.py::test_agent_bridge_allow_edits",
                                 "tests/unit/integrations/test_agent_bridge.py"),
    "fabrication.prusalink_api_key_fallback": (
        "tests/unit/domains/engineering/fabrication/test_prusalink_api_key_fallback.py",),
    "llm_wiki.enabled": (f"{WIKI}/test_store.py", f"{WIKI}/test_check.py", f"{WIKI}/test_rebuild.py",
                         f"{WIKI}/test_mcp_round_trip.py", f"{WIKI}/tools/test_wiki_tools.py"),
    "llm_wiki.user_wikis": (f"{WIKI}/tools/test_wiki_tools.py",),
    "llm_wiki.record_corrections": (f"{WIKI}/tools/test_wiki_tools.py",),
    "integrations.openai_api.auto_approve": (f"{PERMISSIONS}/test_guard_and_learning.py",),
    "integrations.openai_api.prompt_cache_retention": ("tests/unit/api/compat/test_prompt_cache_retention.py",),
    "integrations.browser_extension.computer_access": (
        f"{LIVE}/test_live_opt_in.py::test_browser_extension_computer_access",),
    "integrations.browser_extension.browsing_memory": ("tests/unit/app/test_browser_browsing_memory.py",),
    "integrations.forge.verified_commits": (f"{FORGE}/test_forge_verified_diff.py",),
    "integrations.forge.ci_fix_loop": (f"{FORGE}/test_issue_to_pr_loop.py",),
    "integrations.forge_watch.enabled": (f"{FORGE}/test_forge_watcher.py",),
    "integrations.forge_watch.review_drafts": (f"{FORGE}/test_forge_watcher.py",),
    "integrations.forge_watch.auto_merge": (f"{FORGE}/test_approvals_merge.py",
                                            "tests/unit/coding/approvals/test_approvals_policy.py"),
    "integrations.webhooks.enabled": (f"{LIVE}/test_live_webhooks.py::test_webhooks_to_a_real_receiver",
                                      "tests/unit/integrations/test_keys_webhooks.py"),
    "integrations.automation_git.enabled": ("tests/unit/assistant/scheduler/test_automation_git.py",
                                            "tests/unit/api/test_automation_git_routes.py"),
    "integrations.quotas.enabled": ("tests/unit/security/test_quotas.py",),
    "integrations.scim.enabled": ("tests/unit/security/test_scim.py",),
    "integrations.mcp_serve.ask_agent": ("tests/unit/integrations/test_platform_mcp_ask_agent.py",),
    "integrations.mcp_serve.http": ("tests/clients/test_clients_mcp_http.py",
                                    "tests/unit/api/test_mcp_serve_http_routes.py"),
    "integrations.mcp_serve.http_allow_network": ("tests/clients/test_clients_mcp_http.py",),
    "integrations.mcp_serve.http_oauth": ("tests/clients/test_clients_mcp_oauth.py",),
    "integrations.mcp_serve.codicebook": ("tests/unit/integrations/test_mcp_notebooks.py",
                                          "tests/unit/assistant/artifacts/runtime/test_notebook_cells.py"),
    "interface.notebook_assistant": ("tests/interface/test_codicebook_assistant_interface.py",
                                     "tests/unit/assistant/artifacts/kinds/test_notebook_assist_page.py"),
    "interface.notebook_environments": ("tests/unit/assistant/artifacts/runtime/test_kernel_env.py",
                                        "tests/unit/api/test_artifact_kernel_environment_routes.py",
                                        "tests/unit/assistant/artifacts/kinds/test_notebook_packages_page.py"),
    "interface.notebook_julia_r": ("tests/unit/tools/code/test_notebook_languages.py",
                                   "tests/unit/tools/code/test_notebook_julia_r_kernel.py",
                                   "tests/unit/security/guards/test_destructive_julia_r.py",
                                   "tests/unit/api/test_artifact_kernel_julia_r_routes.py"),
    "agent.desktop_app_capture": ("tests/unit/tools/desktop/test_app_capture.py",),
    "agent.desktop_background_input": ("tests/unit/tools/desktop/test_background_input.py",),
    "desktop_agent.enabled": ("tests/unit/tools/desktop/test_desktop_session.py",
                              "tests/unit/tools/desktop/test_desktop_gate.py",
                              "tests/unit/api/routes/system/test_desktop_agent_routes.py"),
    "desktop_agent.gate_existing_tools": ("tests/unit/tools/desktop/test_desktop_confirm.py",
                                          "tests/unit/tools/desktop/test_desktop_stop.py",
                                          "tests/unit/tools/desktop/test_desktop_stop_live.py"),
    "desktop_agent.capture_stream": ("tests/unit/tools/desktop/test_capture_stream.py",
                                     "tests/unit/tools/desktop/test_screen_portal.py",
                                     "tests/unit/tools/desktop/test_capture_stream_live.py"),
    "desktop_agent.screenshot_helper": ("tests/unit/tools/desktop/test_capture_stream_live.py",),
    "desktop_agent.streaming_planner": ("tests/unit/tools/desktop/test_plan_run.py",
                                        "tests/unit/tools/desktop/test_plan_turn.py",
                                        "tests/unit/tools/desktop/test_plan_steps.py"),
    "desktop_agent.voice": ("tests/unit/tools/desktop/test_desktop_voice.py",
                            "tests/unit/tools/desktop/test_voice_words.py",
                            "tests/unit/tools/desktop/test_voice_endpoint.py",
                            "tests/unit/api/routes/system/test_desktop_voice_routes.py",
                            "tests/unit/tools/desktop/test_desktop_voice_live.py"),
    "desktop_agent.voice_continuous": ("tests/unit/tools/desktop/test_desktop_voice.py",
                                       "tests/unit/api/routes/system/test_desktop_voice_routes.py"),
    "desktop_agent.habit_memory": ("tests/unit/tools/desktop/test_app_notes.py",
                                   "tests/unit/tools/desktop/test_desktop_notes_turns.py"),
    "desktop_agent.visual_handoff": ("tests/unit/tools/desktop/test_visual_handoff.py",
                                     "tests/unit/tools/desktop/test_visual_handoff_live.py"),
    "desktop_agent.client_interface": ("tests/unit/tools/desktop/test_desktop_surface.py",
                                       "tests/unit/api/routes/system/test_desktop_surface_routes.py",
                                       "tests/clients/test_cli_desktop.py"),
    "desktop_agent.role_models": ("tests/unit/tools/desktop/test_desktop_roles.py",
                                  "tests/unit/tools/desktop/test_desktop_roles_seams.py",
                                  "tests/tooling/test_desktop_roles_bench.py"),
    "desktop_agent.overlay": ("tests/unit/tools/desktop/test_overlay.py", "tests/unit/tools/desktop/test_overlay_live.py",
                              "tests/unit/tools/desktop/test_overlay_gnome.py",
                              "tests/unit/api/routes/system/test_desktop_overlay_routes.py",
                              "tests/interface/test_desktop_overlay_interface.py"),
    "interface.notebook_browser_kernel": ("tests/unit/assistant/artifacts/runtime/test_browser_kernel.py",
                                          "tests/interface/test_codicebook_browser_interface.py",
                                          "tests/unit/assistant/artifacts/kinds/test_notebook_browser_page.py"),
    "interface.notebook_widgets": ("tests/unit/tools/code/test_notebook_comms.py",
                                   "tests/unit/api/test_artifact_kernel_widgets_routes.py",
                                   "tests/unit/assistant/artifacts/kinds/test_notebook_widgets_page.py",
                                   "tests/unit/tools/code/test_notebook_widgets_kernel.py"),
    "integrations.mcp_bridge.destructive_hint_confirms": ("tests/unit/integrations/test_mcp_bridge_protocol.py",),
    "integrations.avatar_photo.enabled": ("tests/unit/integrations/test_avatar_photo.py",),
    "agent.escalation_cloud": ("tests/unit/agents/strategy/test_cloud_step_parts.py",
                               "tests/unit/agents/strategy/test_cloud_step_turn.py"),
    "agent.learn_from_user_edits": ("tests/unit/coding/knowledge/test_user_edit_learning.py",),
    "agent.background_commands": ("tests/unit/tools/code/test_background_commands.py",
                                  "tests/interface/test_tool_step_interface.py"),
    "sysadmin.technician": tuple(f"tests/unit/domains/computing/sysadmin/test_technician_{part}.py"
                                 for part in ("webcam", "flow", "offline", "kit", "audio", "disk", "service",
                                              "radio", "cases_flow")),
    "games.godot_bridge": tuple(f"tests/unit/integrations/games/test_game_{part}.py"
                                for part in ("protocol_whitelist", "runner_offline", "playtest_offline"))
    + ("tests/integration/test_game_bridge_godot.py",),
    "integrations.telegram.stream_drafts": ("tests/unit/integrations/channels/test_telegram_drafts.py",),
    "integrations.telegram.approval_buttons": ("tests/unit/integrations/channels/test_telegram_buttons.py",),
    "integrations.telegram.topics": ("tests/unit/integrations/channels/test_telegram_topics.py",),
    "integrations.telegram.rich_messages": ("tests/unit/integrations/channels/test_telegram_rich.py",),
    "integrations.telegram.applice_widgets": ("tests/unit/integrations/channels/test_telegram_widgets.py",
                                              "tests/unit/integrations/channels/test_telegram_widget_compiler.py"),
    "integrations.telegram.voice_replies": ("tests/unit/integrations/channels/test_telegram_voice.py",),
    "integrations.telegram.command_menu": ("tests/unit/integrations/channels/test_telegram_menu.py",),
    "integrations.telegram.reactions_feedback": ("tests/unit/integrations/channels/test_telegram_reactions.py",),
    "integrations.telegram.attentive_notices": ("tests/unit/integrations/channels/test_telegram_notices.py",),
}


def check_key(target: str) -> str:
    """The junit key of a target: "<module stem>::*" for a file, the test's name for "<file>::<test>"."""
    if "::" in target:
        return target.split("::", 1)[1]
    return f"{Path(target).stem}::*"


def file_of(target: str) -> str:
    return target.split("::", 1)[0]


def targets() -> list[str]:
    """Every file once, in a stable order (a single test is run with its whole live module)."""
    seen: list[str] = []
    for files in TESTS.values():
        for target in files:
            if file_of(target) not in seen:
                seen.append(file_of(target))
    return seen


def checks() -> dict[str, tuple[str, ...]]:
    return {switch: tuple(check_key(target) for target in files) for switch, files in TESTS.items()}


def main(argv: list[str] | None = None) -> int:
    parser = standins.trial_parser(__doc__.split("\n\n")[0])
    args = parser.parse_args(argv)
    common.finish_on_sigterm()
    args.out.mkdir(parents=True, exist_ok=True)
    port = standins.pick_port()
    payload = {"receiver_port": port, "ports": [port]}
    return standins.run_trial(TRIAL, None, targets(), checks(), args.facts, args.out, python=args.python,
                              payload=payload)


if __name__ == "__main__":
    sys.exit(main())
