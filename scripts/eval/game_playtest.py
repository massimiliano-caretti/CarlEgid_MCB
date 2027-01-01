"""
A play-test of a real Godot game from the command line (F070, docs/GAME_BRIDGE.md): the owner's way to try the bridge
before the model tool exists. Runs only with games.godot_bridge on (config/settings.local.yaml), as the engine would.

    python scripts/eval/game_playtest.py tests/fixtures/games/flag_runner --script plan.json \\
        --checks '[{"kind": "reach", "state": "reached_flag", "within_seconds": 60}, {"kind": "no_crash"}]'
    python scripts/eval/game_playtest.py <project> --model qwen3.5:9b --goal "reach the flag" --checks checks.json

--script: a JSON file of decisions (each a list of {"cmd": "press" | "release" | "hold" | "step", ...}).
--model: the main model chooses among the declared actions (one call per decision, through Ollama: needs the GPU or
the CPU for the whole episode; never started by CarlEgid on its own).
--declaration: a JSON file of what the game allows, for a game without res://carlegid_bridge.json.
The report is printed; report.json and episode.jsonl stay in <runs_dir>/<run>/.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _json_argument(value: str):
    """A JSON value given inline or as the path of a JSON file."""
    path = Path(value).expanduser()
    return json.loads(path.read_text(encoding="utf-8") if path.is_file() else value)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("project")
    parser.add_argument("--goal", default="")
    parser.add_argument("--checks", default="[]")
    parser.add_argument("--script")
    parser.add_argument("--model")
    parser.add_argument("--declaration")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--decisions", type=int, default=60)
    parser.add_argument("--json", action="store_true", help="print the whole report as JSON")
    args = parser.parse_args()
    if bool(args.script) == bool(args.model):
        parser.error("give either --script or --model")

    from engine.core.settings import get_settings
    from engine.integrations.games import playtest, policies

    settings = get_settings()
    reason = playtest.availability(settings.games)
    if reason:
        print(f"{reason}: set games.godot_bridge: true in config/settings.local.yaml to allow play-tests",
              file=sys.stderr)
        return 2
    spec = playtest.PlaytestSpec(project=args.project, goal=args.goal, checks=_json_argument(args.checks),
                                 seed=args.seed, max_decisions=args.decisions,
                                 declaration=_json_argument(args.declaration) if args.declaration else None)
    if args.script:
        policy = policies.ScriptedPolicy(_json_argument(args.script))
    else:
        from engine.integrations.games.whitelist import load
        from engine.llm.backends.ollama_client import OllamaClient

        declared, _ = load(Path(args.project).expanduser())
        actions = list(declared.actions) if declared else list((spec.declaration or {}).get("actions") or [])
        ask = policies.ollama_ask(OllamaClient(settings.ollama.base_url), args.model)
        policy = policies.ModelPolicy(ask, args.goal, actions, max_decisions=args.decisions)
    runs_dir = playtest.runs_folder(settings.games, settings.paths.data_dir)
    report = asyncio.run(playtest.run_playtest(spec, policy, settings.games, runs_dir=runs_dir))
    print(json.dumps(report, indent=1) if args.json else playtest.report_text(report))
    return 0 if report.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
