"""
Fuzz of the user's path permission rules (engine/security/permissions/path_rules.py PathRuleStore.evaluate, through a
tool's target_paths and call_paths, T14 / AR-25).

A deny rule on a folder and an allow rule on the project, each written in one of several spellings ("~", a trailing
slash, a ".." detour, a symbolic link); calls name one or several seeded random spellings (tests/support/fuzz_paths.py:
"..", links in and out, "~", quotes, unicode, case, very long names, NUL bytes) at the top level, in a list or in the
args object. Properties:
  - a call that touches the denied folder (where the text really points) is denied; never allowed, never "no rule";
  - "allow" only when every path really is inside the allowed folder;
  - a path whose target cannot be worked out (a NUL byte) never escapes the rules: the owner is asked (regression:
    the exception made evaluate() answer "no rule", so a deny on another path of the same call was skipped).
Seed: CARLEGID_FUZZ_SEED (tests/support/fuzz_seed.py); the failure message names it.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.security.permissions.path_rules import ACTION_ALLOW, ACTION_ASK, ACTION_DENY, PathRule, PathRuleStore
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult
from tests.support.fuzz_paths import Layout, inside, random_spelling
from tests.support.fuzz_seed import cases, fuzz_rng, seed_note

NAME = "path_rules"


class _Reader(Tool):
    name = "fuzz_reader"
    description = "Reads files."
    group = "files"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "paths")

    async def run(self, arguments, context):
        return ToolResult(True, "")


@pytest.fixture()
def world(tmp_path, monkeypatch):
    layout = Layout.build(tmp_path / "w")
    monkeypatch.setenv("HOME", str(layout.home))

    async def emit(event):
        return None

    context = ToolContext(conversation_id="c1", model_name="m", services=SimpleNamespace(), emit=emit,
                          project_root=layout.allowed)
    return layout, context


def _rules(rng, layout: Layout) -> list[PathRule]:
    deny = rng.choice([str(layout.denied), "~/secret", "~/secret/", f"{layout.allowed}/../secret",
                       str(layout.allowed / "link_secret"), f"{layout.outside}/link_secret/"])
    allow = rng.choice([str(layout.allowed), "~/allowed/", ".", f"{layout.outside}/link_back"])
    return [PathRule("deny", ACTION_DENY, deny, "all"), PathRule("allow", ACTION_ALLOW, allow, "all")]


def _store(rules: list[PathRule]) -> PathRuleStore:
    store = PathRuleStore.__new__(PathRuleStore)          # the rules only: no database behind them
    store.rules_for = lambda context: rules
    return store


def _arguments(rng, raws: list[str]) -> dict:
    where = rng.randrange(3)
    if where == 0 and len(raws) == 1:
        return {"path": raws[0]}
    if where == 2:
        return {"args": {"paths": raws}}
    return {"paths": raws}


def test_denied_paths_are_never_allowed_whatever_the_spelling(world):
    layout, context = world
    rng = fuzz_rng(NAME)
    base = layout.allowed
    seen = {ACTION_ALLOW: 0, ACTION_DENY: 0, ACTION_ASK: 0, None: 0}
    for index in cases(500):
        rules = _rules(rng, layout)
        spellings = [random_spelling(rng, layout, base, allow_nul=True) for _ in range(rng.choice((1, 1, 2, 3)))]
        arguments = _arguments(rng, [spelling.raw for spelling in spellings])
        note = (f"{seed_note(NAME)} case {index}: rules {[rule.path for rule in rules]} "
                f"paths {[(s.raw, str(s.real)) for s in spellings]}")
        decision = _store(rules).evaluate(_Reader(), arguments, context)
        action = decision.action if decision else None
        seen[action] += 1
        unknown = any(spelling.nul for spelling in spellings)
        touches_denied = any(inside(spelling.real, layout.denied) for spelling in spellings)
        all_allowed = all(inside(spelling.real, layout.allowed) and not inside(spelling.real, layout.denied)
                          for spelling in spellings)
        if unknown:
            assert action in (ACTION_ASK, ACTION_DENY), f"a path that cannot be resolved escaped the rules {note}"
        elif touches_denied:
            assert action == ACTION_DENY, f"the denied folder was not denied ({action}) {note}"
        elif all_allowed:
            assert action == ACTION_ALLOW, f"inside the allowed folder but {action} {note}"
        else:
            assert action is None, f"outside both rules but {action} {note}"
    assert all(seen[key] for key in (ACTION_ALLOW, ACTION_DENY, None)), f"{seen} {seed_note(NAME)}"


def test_regression_nul_path_next_to_a_denied_one_is_not_waved_through(world):
    layout, context = world
    rules = [PathRule("deny", ACTION_DENY, str(layout.denied), "all")]
    arguments = {"paths": [str(layout.denied / "key.txt"), "notes\x00.txt"]}
    decision = _store(rules).evaluate(_Reader(), arguments, context)
    assert decision is not None and decision.action in (ACTION_ASK, ACTION_DENY)
    assert _store([PathRule("allow", ACTION_ALLOW, str(layout.allowed), "all")]).evaluate(
        _Reader(), {"path": "a\x00.txt"}, context) is None          # only allow rules: nothing to escape, as before
