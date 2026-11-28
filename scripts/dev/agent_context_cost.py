"""
Context cost of every domain agent and built-in specialist: the role prompt and the tool schemas one delegated run
sends to the model, in estimated tokens (engine/llm/context/context_builder/ estimate, the one the context budget uses).

    python scripts/dev/agent_context_cost.py [--json out.json] [--tools]

The dependency report is the one of THIS computer (installed / missing programs change it). --tools also lists each
agent's heaviest tool schemas. Read only: nothing is started, no model is called.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _schemas(tools) -> dict[str, str]:
    return {tool.name: json.dumps(tool.schema(), ensure_ascii=False) for tool in tools}


def tool_sets() -> list[dict]:
    """
    The tool list one delegated run of every domain agent and built-in specialist offers: rows of name, kind
    ("domain" / "specialist"), tools and prompt (a function building the role prompt). Shared with the schema token
    ratchet (tests/unit/tools/framework/test_schema_tokens.py).
    """
    from engine.domains.framework import registry
    from engine.domains.framework.registry import EXCLUDED_TOOLS, MAX_AGENT_TOOLS, role_prompt
    from engine.agents.prompts.prompts import build_specialist_prompt
    from engine.agents.specialists.specialists import SPECIALISTS
    from engine.core.settings import get_settings
    from engine.tools.framework.registry import default_tools

    shared = {tool.name: tool for tool in default_tools()}
    for agent in registry.all_agents():                  # the main-loop tools other agents may name
        for factory in agent.main_tools:
            try:
                tool = factory()
            except Exception:
                continue
            shared.setdefault(tool.name, tool)
    rows = []
    workspace = Path("/workspace")
    for agent in sorted(registry.all_agents(), key=lambda a: a.name):
        own = []
        for factory in agent.agent_tools:
            try:
                own.append(factory())
            except Exception:
                continue
        own_names = {tool.name for tool in own}
        names = [n for n in dict.fromkeys(agent.tools) if n not in EXCLUDED_TOOLS and n not in own_names]
        names = names[:max(MAX_AGENT_TOOLS - len(own), 0)]
        tools = [shared[n] for n in names if n in shared] + own
        rows.append({"name": agent.name, "kind": "domain", "tools": tools, "prompt": lambda agent=agent: (
            build_specialist_prompt(role_prompt(agent, get_settings()), workspace, installs=False))})
    for spec in SPECIALISTS.values():
        tools = [shared[n] for n in spec.tool_names if n in shared]
        rows.append({"name": spec.name, "kind": "specialist", "tools": tools,
                     "prompt": lambda spec=spec: build_specialist_prompt(spec.role_prompt, workspace)})
    return rows


def measure() -> list[dict]:
    from engine.llm.context.context_builder import estimate_text_tokens

    return [_row(row["name"], row["kind"], row["prompt"](), _schemas(row["tools"]), estimate_text_tokens)
            for row in tool_sets()]


def _row(name, kind, prompt, schemas, estimate) -> dict:
    schema_tokens = {tool: estimate(text) for tool, text in schemas.items()}
    return {"name": name, "kind": kind, "tools": len(schemas), "prompt_tokens": estimate(prompt),
            "schema_tokens": sum(schema_tokens.values()),
            "total_tokens": estimate(prompt) + sum(schema_tokens.values()),
            "heaviest": sorted(schema_tokens.items(), key=lambda item: -item[1])[:5]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--json", help="also write the rows to this JSON file")
    parser.add_argument("--tools", action="store_true", help="list each agent's heaviest tool schemas")
    args = parser.parse_args()
    rows = measure()
    print(f"{'agent':16} {'kind':10} {'tools':>5} {'prompt':>7} {'schemas':>8} {'total':>7}")
    for row in rows:
        print(f"{row['name']:16} {row['kind']:10} {row['tools']:>5} {row['prompt_tokens']:>7} "
              f"{row['schema_tokens']:>8} {row['total_tokens']:>7}")
        if args.tools:
            print("    " + ", ".join(f"{name} {tokens}" for name, tokens in row["heaviest"]))
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
