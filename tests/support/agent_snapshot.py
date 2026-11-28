"""
Snapshot of everything the built-in domain agents produce from their declarations (I172): the fields of each
DomainAgent, the line offered to the model, its on-demand candidate, the role prompt of its runs, the spec of a
delegated run (tool names) and the tools it declares. tests/fixtures/domain_agents_snapshot.json was written from
the agent.py declarations BEFORE they moved to one <name>.md per agent; tests/unit/domains/framework/
test_agent_snapshot.py asserts the agents still produce exactly the same.

The dependency report of the role prompt depends on what this computer has installed, so it is left out here (the
dependencies themselves are in the snapshot). Long texts (playbook, role prompt) are kept as their SHA-256 and
length, and so are the parts that stay Python (dependencies, online services) and the candidate (built from the
fields listed in full).

The built-in specialists (coder, researcher, documents, media, computer, email, explorer) have their own snapshot,
tests/fixtures/specialists_snapshot.json (I173): written from the inline SPECIALISTS dict BEFORE they moved to one
<name>.md each (engine/agents/specialists/builtin/), with their texts in full (they are short): order, summary, role
prompt, tool names, the explorer's tools and the default tool set of a custom agent without an allowlist.

    python -m tests.support.agent_snapshot --write     # only when an agent is changed ON PURPOSE (writes both)
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

SNAPSHOT = Path(__file__).resolve().parents[1] / "fixtures" / "domain_agents_snapshot.json"
SPECIALISTS_SNAPSHOT = SNAPSHOT.with_name("specialists_snapshot.json")


def _digest(text: str) -> dict[str, Any]:
    return {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "chars": len(text)}


REPO_ROOT = str(Path(__file__).resolve().parents[2])   # paths under the checkout (data dir) differ per worktree


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True).replace(REPO_ROOT, "<repo>")


def _callable_name(item: Any) -> str | None:
    if item is None:
        return None
    return f"{getattr(item, '__module__', '?')}.{getattr(item, '__qualname__', repr(item))}"


def _fields(agent: Any) -> dict[str, Any]:
    from engine.domains.framework import registry

    data: dict[str, Any] = {}
    for spec_field in dataclasses.fields(agent):
        value = getattr(agent, spec_field.name)
        if spec_field.name == "playbook":
            data["playbook"] = _digest(registry.playbook_text(agent))
        elif spec_field.name in ("agent_tools", "main_tools"):
            data[spec_field.name] = [_callable_name(factory) for factory in value]
        elif spec_field.name in ("network_access", "report_check"):
            data[spec_field.name] = _callable_name(value)
        elif spec_field.name in ("dependencies", "online"):
            data[spec_field.name] = _digest(_json([dataclasses.asdict(item) for item in value]))
        else:
            data[spec_field.name] = list(value) if isinstance(value, tuple) else value
    return data


def _run_spec(name: str) -> dict[str, Any]:
    """The spec of a delegated run (helpers left out: they depend on Julia being installed; can_call is a field)."""
    from engine.agents.delegation.helpers import MAX_DEPTH
    from engine.domains.framework import registry

    context = SimpleNamespace(services=SimpleNamespace(settings=None), restricted=False, user_id=None,
                              computer_access=True, delegation_depth=MAX_DEPTH, agent_label="")
    run = registry.domain_run(name, context)
    assert run is not None, name
    return {"spec_name": run.spec.name, "spec_summary": _digest(run.spec.summary),
            "tool_names": list(run.spec.tool_names), "extra_tools": sorted(tool.name for tool in run.extra_tools)}


def build() -> dict[str, Any]:
    """The snapshot of every built-in agent, by name (dependency probing replaced by "nothing to report")."""
    from engine.domains.framework import dependencies, registry

    original = dependencies.check
    dependencies.check = lambda deps, settings=None, **kwargs: []
    try:
        agents = {}
        candidates = {candidate.name: candidate for candidate in registry.candidates(None, False)}
        restricted = sorted(candidate.name for candidate in registry.candidates(None, True))
        for agent in sorted(registry.all_agents(), key=lambda item: item.name):
            agents[agent.name] = {
                "fields": _fields(agent),
                "summary": agent.summary,
                "offer_line": agent.offer_line,
                "validate": registry.validate(agent),
                "candidate": _digest(_json(dataclasses.asdict(candidates[agent.name]))),
                "role_prompt": _digest(registry.role_prompt(agent, None)),
                "run": _run_spec(agent.name),
                "declared_tools": sorted(registry.declared_tool_names(agent)),
            }
        return {"agents": agents, "offered_to_network_users": restricted,
                "reference_texts": _digest("\n".join(registry.reference_texts()))}
    finally:
        dependencies.check = original


def build_specialists() -> dict[str, Any]:
    """The snapshot of the built-in specialists, in their order (texts in full)."""
    from engine.agents.specialists import specialists

    return {
        "order": list(specialists.SPECIALISTS),
        "specialists": {name: {"name": spec.name, "summary": spec.summary, "role_prompt": spec.role_prompt,
                               "tool_names": list(spec.tool_names)}
                        for name, spec in specialists.SPECIALISTS.items()},
        "summaries": specialists.specialist_summaries(),
        "explorer_tools": list(specialists.EXPLORER_TOOLS),
        "explorer": {"name": specialists.EXPLORER.name, "summary": specialists.EXPLORER.summary,
                     "role_prompt": specialists.EXPLORER.role_prompt},
        "custom_default_tools": list(specialists.CODE_TOOLS + specialists.CODE_EDIT_TOOLS + specialists.GIT_TOOLS
                                     + specialists.FILE_TOOLS + specialists.WEB_TOOLS),
    }


def _dump(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=1, ensure_ascii=False, sort_keys=True) + "\n"


def write() -> None:
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    SNAPSHOT.write_text(_dump(build()), encoding="utf-8")
    SPECIALISTS_SNAPSHOT.write_text(_dump(build_specialists()), encoding="utf-8")


if __name__ == "__main__":
    if "--write" not in sys.argv:
        sys.exit("usage: python -m tests.support.agent_snapshot --write")
    write()
    print(f"{SNAPSHOT}: {len(build()['agents'])} agents")
    print(f"{SPECIALISTS_SNAPSHOT}: {len(build_specialists()['order'])} specialists")
