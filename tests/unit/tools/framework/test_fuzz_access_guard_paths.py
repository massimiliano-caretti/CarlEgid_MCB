"""
Fuzz of a network user's path guard (engine/tools/framework/access_guard.py check_restricted_call, T14 / AR-25).

Seeded random spellings (tests/support/fuzz_paths.py: "..", symbolic links in and out, "~", quotes, unicode, case,
very long names, trailing slashes, NUL bytes, relative and absolute) are given as a top-level path, inside a list,
inside the operation's args object and inside a list of objects there. Properties:
  - an allowed call never lets the tool reach outside the user's own chat folders: every path argument after the
    check, resolved the way the tool resolves it (resolve_target), is inside them;
  - a spelling that really points outside them (by construction, unquoted) is refused (or raises: the loop turns
    that into a refusal);
  - a spelling that really points inside (unquoted, no NUL) is accepted.
Seed: CARLEGID_FUZZ_SEED (tests/support/fuzz_seed.py); the failure message names it.
"""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.framework.access_guard import check_restricted_call
from engine.tools.framework.base import PATH_SCOPE_READ, Tool, ToolContext, ToolResult, resolve_target
from tests.support.fuzz_paths import Layout, inside, random_spelling
from tests.support.fuzz_seed import cases, fuzz_rng, seed_note

NAME = "access_guard_paths"


class _Reader(Tool):
    name = "fuzz_reader"
    description = "Reads files."
    group = "files"
    path_scope = PATH_SCOPE_READ
    path_arguments = ("path", "paths")
    input_schema = {"type": "object", "properties": {"path": {"type": "string"}}}

    async def run(self, arguments, context):
        return ToolResult(True, "")


class _Conversations:
    OWNERS = {"allowed": "u1", "secret": "u2"}

    def get_conversation(self, conversation_id):
        owner = self.OWNERS.get(conversation_id)
        return {"id": conversation_id, "user_id": owner} if owner else None

    @staticmethod
    def belongs_to(conversation, user_id):
        return bool(conversation) and conversation.get("user_id") == user_id


@pytest.fixture()
def world(tmp_path, monkeypatch):
    layout = Layout.build(tmp_path / "w")
    files = layout.root / "files"
    (files / "allowed").mkdir(parents=True)
    (files / "secret").mkdir()
    monkeypatch.setenv("HOME", str(layout.home))
    paths = SimpleNamespace(workspace_dir=layout.home, files_dir=files, data_dir=layout.root / "data")
    services = SimpleNamespace(settings=SimpleNamespace(paths=paths), conversations=_Conversations())

    async def emit(event):
        return None

    context = ToolContext(conversation_id="allowed", model_name="m", services=services, emit=emit,
                          user_id="u1", restricted=True)
    area = [layout.allowed, files / "allowed"]
    return layout, context, area


def _place(rng, raw: str) -> tuple[dict, list[tuple[str, ...]]]:
    """The raw path put somewhere in a call: (arguments, where to read the checked values back)."""
    where = rng.randrange(4)
    if where == 0:
        return {"path": raw}, [("path",)]
    if where == 1:
        return {"paths": ["a.txt", raw]}, [("paths", 0), ("paths", 1)]
    if where == 2:
        return {"args": {"file": raw}}, [("args", "file")]
    return {"args": {"fragments": [{"path": "a.txt"}, {"path": raw}]}}, [("args", "fragments", 0, "path"),
                                                                        ("args", "fragments", 1, "path")]


def _value(arguments, keys):
    for key in keys:
        arguments = arguments[key]
    return arguments


def test_restricted_paths_never_leave_the_users_chats(world):
    layout, context, area = world
    rng = fuzz_rng(NAME)
    base = Path(os.path.realpath(context.workspace))
    checked = refused = 0
    for index in cases(400):
        spelling = random_spelling(rng, layout, base, allow_nul=True)
        arguments, places = _place(rng, spelling.raw)
        note = f"{seed_note(NAME)} case {index}: {spelling.raw!r} -> {spelling.real}"
        try:
            refusal = asyncio.run(check_restricted_call(_Reader(), arguments, context))
        except (ValueError, OSError):
            refusal = "raised"                       # the loop turns it into an invalid-input refusal
        if refusal:
            refused += 1
            expected_inside = not spelling.quoted and not spelling.nul and inside(spelling.real, area)
            assert not expected_inside, f"false refusal ({refusal}) {note}"
            continue
        checked += 1
        assert not spelling.nul, f"a NUL path accepted {note}"
        for keys in places:
            final = resolve_target(str(_value(arguments, keys)), base)
            assert inside(final, area), f"allowed outside the user's chats: {final} {note}"
        if not spelling.quoted:
            assert inside(spelling.real, area), f"accepted a path that points outside {note}"
    assert checked and refused, f"the generator must produce both outcomes {seed_note(NAME)}"
