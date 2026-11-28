"""
Schema token ratchet (AR-23): the tool schemas sent to the model only shrink, unless the owner approves growth.

Every tool schema is measured as the model receives it (json.dumps(tool.schema()), the estimator of
engine/llm/context/context_builder/, the one the context budget uses), per tool (every registered tool:
tests/support/registered_tools.py) and per set: default_tools(), the hot sets of the tool selector (CORE_TOOLS for a
conversation, CODING_TOOLS for coding, engine/agents/tool_choice/tool_selector.py) and the set of one delegated run
of each domain agent and built-in specialist (scripts/dev/agent_context_cost.py, tool_sets()).

tests/support/schema_tokens_baseline.json records the accepted numbers. The test fails when
  - a tool or a set is above its baseline + TOLERANCE (2%): trim the schema (descriptions, enums, operation
    catalogue); never raise a test's num_ctx / token budget to absorb the growth;
  - a tool or a set is below its baseline - TOLERANCE, or gone: run
    `python tests/unit/tools/framework/test_schema_tokens.py --shrink` (it lowers the numbers and drops what is gone;
    it never raises one);
  - a tool or a set is new (not in the baseline).
Raising a number, or adding a new tool / set, is a hand edit made only with the owner's OK, written next to the
number: the entry becomes {"tokens": 1234, "owner_ok": "2026-10-20 owner: <who approved what, why>"}. A later
--shrink below an approved number turns the entry back into a plain number.
"""

from __future__ import annotations

import importlib.util
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
BASELINE = ROOT / "tests" / "support" / "schema_tokens_baseline.json"
COST_SCRIPT = ROOT / "scripts" / "dev" / "agent_context_cost.py"
TOLERANCE = 0.02
NOTE = ("Estimated schema tokens per tool and per tool set (tests/unit/tools/framework/test_schema_tokens.py). The "
        "numbers only go down (`python tests/unit/tools/framework/test_schema_tokens.py --shrink` after a trim); a "
        "number goes up, or a new entry is added, only with the owner's OK written next to it: "
        "{\"tokens\": N, \"owner_ok\": \"<date> owner: <what was approved, why>\"}.")


def _cost_script():
    spec = importlib.util.spec_from_file_location("agent_context_cost", COST_SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _tokens(tools) -> dict[str, int]:
    from engine.llm.context.context_builder import estimate_text_tokens

    return {tool.name: estimate_text_tokens(json.dumps(tool.schema(), ensure_ascii=False)) for tool in tools}


def current_tokens() -> dict[str, dict[str, int]]:
    """{"tools": {tool: tokens}, "sets": {set: total tokens}} of this code base."""
    from engine.agents.tool_choice.tool_selector import CODING_TOOLS, CORE_TOOLS
    from engine.tools.framework.registry import default_tools
    from tests.support.registered_tools import unique_tools

    per_tool = _tokens(unique_tools().values())
    default = _tokens(default_tools())
    sets = {"default_tools": sum(default.values()),
            "hot:conversation": sum(default[name] for name in CORE_TOOLS if name in default),
            "hot:coding": sum(default[name] for name in CODING_TOOLS if name in default)}
    for row in _cost_script().tool_sets():
        sets[f"{row['kind']}:{row['name']}"] = sum(_tokens(row["tools"]).values())
    return {"tools": dict(sorted(per_tool.items())), "sets": dict(sorted(sets.items()))}


def _number(entry) -> int:
    return int(entry["tokens"]) if isinstance(entry, dict) else int(entry)


def load_baseline() -> dict[str, dict]:
    data = json.loads(BASELINE.read_text(encoding="utf-8")) if BASELINE.exists() else {}
    return {"tools": data.get("tools", {}), "sets": data.get("sets", {})}


def write_baseline(baseline: dict[str, dict]) -> None:
    BASELINE.write_text(json.dumps({"note": NOTE, "tolerance": TOLERANCE,
                                    "tools": dict(sorted(baseline["tools"].items())),
                                    "sets": dict(sorted(baseline["sets"].items()))},
                                   indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def compare(current: dict[str, dict], baseline: dict[str, dict]) -> dict[str, list[str]]:
    """The ratchet findings: grown / new (fail: trim, or the owner's OK), shrunk / gone (fail: run --shrink)."""
    found = {"grown": [], "new": [], "shrunk": [], "gone": []}
    for kind in ("tools", "sets"):
        accepted, now = baseline[kind], current[kind]
        for name, tokens in now.items():
            if name not in accepted:
                found["new"].append(f"{kind}/{name} {tokens}")
                continue
            limit = _number(accepted[name])
            if tokens > math.floor(limit * (1 + TOLERANCE)):
                found["grown"].append(f"{kind}/{name} {limit} -> {tokens} (+{(tokens - limit) / limit:.1%})")
            elif tokens < math.ceil(limit * (1 - TOLERANCE)):
                found["shrunk"].append(f"{kind}/{name} {limit} -> {tokens}")
        found["gone"] += [f"{kind}/{name}" for name in accepted if name not in now]
    return found


def shrunk(current: dict[str, dict], baseline: dict[str, dict]) -> dict[str, dict]:
    """The baseline lowered to the current numbers where they are lower, without the entries that are gone."""
    result = {}
    for kind in ("tools", "sets"):
        result[kind] = {}
        for name, entry in baseline[kind].items():
            if name in current[kind]:
                tokens = current[kind][name]
                result[kind][name] = tokens if tokens < _number(entry) else entry
    return result


def test_schema_tokens_stay_within_the_baseline():
    found = compare(current_tokens(), load_baseline())
    assert not (found["grown"] or found["new"]), (
        "tool schemas above tests/support/schema_tokens_baseline.json + 2% (trim the schema; never raise a test's "
        "num_ctx or budget; a higher number or a new entry only with the owner's OK written next to it, see the "
        f"module docstring): grown {found['grown']}, new {found['new']}")
    assert not (found["shrunk"] or found["gone"]), (
        "schemas smaller than the baseline: run `python tests/unit/tools/framework/test_schema_tokens.py --shrink` "
        f"(shrunk {found['shrunk']}, gone {found['gone']})")


def test_every_raised_entry_carries_the_owners_ok():
    baseline = load_baseline()
    bare = [f"{kind}/{name}" for kind in ("tools", "sets") for name, entry in baseline[kind].items()
            if isinstance(entry, dict) and not str(entry.get("owner_ok") or "").strip()]
    assert not bare, f"entries with a raised number but no owner_ok note: {bare}"


def test_the_ratchet_sees_growth_new_shrink_and_gone():
    baseline = {"tools": {"a": 100, "b": {"tokens": 200, "owner_ok": "x"}, "c": 100, "d": 50}, "sets": {"s": 1000}}
    current = {"tools": {"a": 102, "b": 205, "c": 97, "e": 10}, "sets": {"s": 980}}
    found = compare(current, baseline)
    assert [item.split()[0] for item in found["grown"]] == ["tools/b"]      # 102 is within +2%, 205 is not
    assert found["new"] == ["tools/e 10"] and found["gone"] == ["tools/d"]
    assert found["shrunk"] == ["tools/c 100 -> 97"]                          # 980 is within -2% of 1000
    lowered = shrunk(current, baseline)
    assert lowered["tools"] == {"a": 100, "b": {"tokens": 200, "owner_ok": "x"}, "c": 97}
    assert lowered["sets"] == {"s": 980}


if __name__ == "__main__":
    os.environ.setdefault("CARLEGID_PROGRAM_AUTODETECT", "0")                # as tests/conftest.py
    sys.path.insert(0, str(ROOT))
    if sys.argv[1:] == ["--shrink"]:
        write_baseline(shrunk(current_tokens(), load_baseline()))
        print("baseline shrunk")
    elif sys.argv[1:] == ["--create"] and not BASELINE.exists():           # first run only: never overwrites
        write_baseline(current_tokens())
        print("baseline created")
    elif sys.argv[1:] == ["--report"]:                                       # read only: the numbers vs the baseline
        tokens = current_tokens()
        print(json.dumps({"default_tools": tokens["sets"]["default_tools"],
                          "hot:conversation": tokens["sets"]["hot:conversation"],
                          "hot:coding": tokens["sets"]["hot:coding"], "tools": len(tokens["tools"]),
                          **compare(tokens, load_baseline())}, indent=1))
    else:
        print("usage: test_schema_tokens.py --shrink | --report")
