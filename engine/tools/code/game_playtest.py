"""
game_playtest: a Godot 4 game played and checked by CarlEgid, from the chat (docs/GAME_BRIDGE.md).

The tool turns its arguments into a PlaytestSpec and a policy and calls engine/integrations/games/playtest.py, which
does the work: a scratch copy of the project in bubblewrap (no network, only the copy writable), only the actions the
game declares, a deterministic episode log, the caps of the `games` settings. The person's project is only read.

Registered only while games.godot_bridge is on; keyword-only (a request about a game engine,
tool_selector/game_engine_words.py); policy `ask`: it starts a program. Its 311 schema tokens were approved by the
owner on 2026-12-22 (tests/support/schema_tokens_baseline.json).
"""

from __future__ import annotations

from pathlib import Path

from engine.core.i18n import msg
from engine.core.service_views import ModelAccess, SettingsView, ToolCatalogue
from engine.tools.framework.base import ERROR_INVALID_INPUT, PATH_SCOPE_READ, Tool, ToolContext, ToolResult
from engine.tools.framework.definition import ToolAnnotations

NAME = "game_playtest"
MODEL, SCRIPTED = "model", "scripted"
MODEL_DECISIONS = 60                        # one model call each: the episode's own caps usually end it before
NOT_A_PROJECT = "there is no project.godot in {folder}: give the folder of the Godot project."
NO_ACTIONS = ("the game declares no actions for CarlEgid (carlegid_bridge.json in the project's folder, "
              "docs/GAME_BRIDGE.md): a play-test by the model needs them.")


class GamePlaytestTool(Tool):
    name = NAME
    title = "Play-test a Godot game"
    group = "code"
    keyword_only = True
    owner_only = True                       # it starts a program on this computer
    path_scope = PATH_SCOPE_READ            # the project is copied, never written
    path_arguments = ("project",)
    description = ("Play-test a sandboxed copy of a Godot 4 project, with only the actions the game declares. "
                   "Returns each check passed or failed.")
    input_schema = {
        "type": "object",
        "properties": {
            "project": {"type": "string", "description": "Folder with project.godot."},
            "goal": {"type": "string", "description": "What to achieve."},
            "checks": {"type": "array", "description": "What must hold.", "items": {"type": "object", "properties": {
                "kind": {"type": "string",
                         "description": "reach {state | node, target, distance; within_seconds}, no_crash, no_errors, "
                                        "min_fps {fps}, state_equals {key, value}."}}}},
            "policy": {"type": "string", "enum": [MODEL, SCRIPTED],
                       "description": "model: you choose each action; scripted: run script."},
            "script": {"type": "array", "items": {"type": "array", "items": {"type": "object"}},
                       "description": "Decisions, each a list of {cmd: press | release | hold | step, action, frames}."},
            "seed": {"type": "integer", "description": "Random seed."},
        },
        "required": ["project", "goal"],
    }
    annotations = ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                  open_world_hint=False)

    def permission_summary(self, arguments: dict) -> str:
        return msg("Play-test a copy of the Godot game in {folder}", folder=str(arguments.get("project") or "")[:200])

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.integrations.games import playtest

        services: SettingsView = context.services
        games = services.settings.games
        reason = playtest.availability(games)
        if reason:
            return ToolResult.failure(f"Play-test not run: {reason}.")
        targets = self.target_paths({"project": arguments.get("project")}, context)
        project = targets[0] if targets else None
        if project is not None and project.name == "project.godot":
            project = project.parent
        if project is None or not (project / "project.godot").is_file():
            return ToolResult.failure("Play-test not run: " + NOT_A_PROJECT.format(
                folder=project or "the given folder"), ERROR_INVALID_INPUT)
        policy, problem = _policy(arguments, project, context)
        if problem:
            return ToolResult.failure(f"Play-test not run: {problem}", ERROR_INVALID_INPUT)
        spec = playtest.PlaytestSpec(project=str(project), goal=str(arguments.get("goal") or ""),
                                     checks=list(arguments.get("checks") or []), seed=int(arguments.get("seed") or 0))
        await context.status(msg("Play-testing a copy of the game: {name}", name=project.name))
        try:
            report = await playtest.run_playtest(spec, policy, games, runs_dir=playtest.runs_folder(
                games, Path(services.settings.paths.data_dir)))
        except ValueError as error:                       # a check that does not exist, or without its fields
            return ToolResult.failure(f"Play-test not run: {error}", ERROR_INVALID_INPUT)
        text = playtest.report_text(report)
        return ToolResult.failure(text) if report.get("refused_run") else ToolResult(text)


def _policy(arguments: dict, project: Path, context: ToolContext):
    """(the policy, "") or (None, why there is none): the given script, or the turn's model among the declared actions."""
    from engine.integrations.games import policies
    from engine.integrations.games.whitelist import load

    script = arguments.get("script") or []
    if arguments.get("policy") == SCRIPTED or (script and not arguments.get("policy")):
        return (policies.ScriptedPolicy(script), "") if script else (None, "policy scripted needs a script.")
    declared, problems = load(project)
    if declared is None or not declared.actions:
        return None, "; ".join(problems) or NO_ACTIONS
    models: ModelAccess = context.services
    ask = policies.ollama_ask(models.ollama, context.model_name)
    return policies.ModelPolicy(ask, str(arguments.get("goal") or ""), list(declared.actions),
                                max_decisions=MODEL_DECISIONS), ""


def register_game_tool(services: ToolCatalogue) -> bool:
    """game_playtest into the registry while games.godot_bridge is on (once). True when registered."""
    if not getattr(getattr(getattr(services, "settings", None), "games", None), "godot_bridge", False):
        return False
    if services.tools.get(NAME) is None:
        services.tools.register(GamePlaytestTool())
    return True
