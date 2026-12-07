"""The compact coding base and the keyword guard of a coding turn (agent.coding_lean_tools, agent.coding_keyword_guard)."""

import asyncio
from types import SimpleNamespace

from engine.agents.tool_choice.tool_selector import CODING_TOOLS, ToolSelector
from engine.agents.tool_choice.tool_selector import coding_base
from engine.agents.strategy.harness_profile import LEAN_TOOLS


class _Registry:
    def all(self):
        return []

    def select(self, names, computer_access=True):
        return [SimpleNamespace(name=name) for name in names]

    def get(self, name):
        return SimpleNamespace(name=name)


def _names(text, **switches):
    selector = ToolSelector(_Registry(), None, "embed")
    return [tool.name for tool in asyncio.run(selector.select(text, True, coding=True, **switches))]


def test_compact_base_is_the_lean_set_with_find_tools():
    names = _names("", compact_base=True)
    assert names[0] == "find_tools" and set(names) - {"find_tools"} <= LEAN_TOOLS
    assert "update_working_memory" not in names and "explore" not in names
    assert "explore" in _names("", compact_base=True, large_project=True)
    assert _names("") == list(CODING_TOOLS)


def test_guard_ignores_identifiers_and_caps_the_extras():
    text = "tests/test_cal.py::test_due_on_sunday fails, see `send_email` and meetingRoom"
    assert not any(name.startswith(("calendar", "send_email")) for name in _names(text, keyword_guard=True))
    assert any(name.startswith("calendar") for name in _names(text))
    assert any(name.startswith("calendar") for name in _names("the meeting is on sunday", keyword_guard=True))
    extras = set(_names("email parser, pdf export, calendar, music and video", keyword_guard=True)) - set(CODING_TOOLS)
    assert len(extras) <= coding_base.MAX_KEYWORD_EXTRAS


def test_large_project_counts_source_files(tmp_path):
    assert not coding_base.is_large_project(None) and not coding_base.is_large_project(tmp_path)
    (tmp_path / "node_modules").mkdir()
    for index in range(40):
        (tmp_path / "node_modules" / f"m{index}.js").write_text("")
    assert not coding_base.is_large_project(tmp_path)
    for index in range(coding_base.LARGE_PROJECT_FILES):
        (tmp_path / f"m{index}.py").write_text("")
    assert coding_base.is_large_project(tmp_path)


def _turn(tools, **fields):
    defaults = dict(coding_task=True, narrowed=False, plan_turn=False, lean=False, cpu_lane=False, read_only_request=False,
                    project_read_only=False, project_policy=None, user_text="commit and push", loop=SimpleNamespace(
                        _tools={name: None for name in tools}, _hidden_tools={}),
                    tool_context=SimpleNamespace(computer_access=True))
    return SimpleNamespace(**{**defaults, **fields})


def _services(**agent):
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(**agent)), tools=_Registry())


def test_what_the_compact_base_leaves_out_stays_callable_but_never_ask_user():
    from engine.agents.chat.turn_phases.loop_run import keep_coding_callable

    turn = _turn(["read_file"])
    keep_coding_callable(_services(coding_lean_tools=True), turn, SimpleNamespace(fixed_tools=None))
    assert "update_todos" in turn.loop._hidden_tools and "delegate_task" in turn.loop._hidden_tools
    assert "ask_user" not in turn.loop._hidden_tools and "read_file" not in turn.loop._hidden_tools


def test_a_narrowed_or_read_only_turn_gets_nothing_back():
    from engine.agents.chat.turn_phases.loop_run import keep_coding_callable

    for fields in ({"narrowed": True}, {"read_only_request": True}, {"plan_turn": True}, {"coding_task": False}):
        turn = _turn(["read_file"], **fields)
        keep_coding_callable(_services(coding_lean_tools=True), turn, SimpleNamespace(fixed_tools=None))
        assert not turn.loop._hidden_tools


def test_undo_changes_is_offered_in_coding_only_when_the_request_asks_to_undo():
    """dual-9b-v2 (2026-11-22): both failed runs of arm A called undo_changes and wiped the model's own edits."""
    import asyncio
    from types import SimpleNamespace

    from engine.agents.tool_choice.tool_selector import ToolSelector

    class Registry:
        def all(self):
            return []

        def select(self, names, computer_access=True):
            return [SimpleNamespace(name=name) for name in names]

        def get(self, name):
            return SimpleNamespace(name=name)

    def names(text):
        return [t.name for t in asyncio.run(ToolSelector(Registry(), None, "embed").select(text, True, coding=True))]

    assert "undo_changes" not in names("fix the off-by-one in src/pager.py and add a test")
    assert "undo_changes" in names("annulla le modifiche che hai fatto a pager.py")
    assert "undo_changes" in names("revert your last changes")


# --------------------------------------------------------------------------- #
# I217 M0 e: the CORE arm of the tool-count A/B (agent.tool_extras, the request's tool_extras)
# --------------------------------------------------------------------------- #

class _Client:
    """An embedding stub that ranks every tool as relevant: the semantic extras would be filled."""

    def __init__(self):
        self.calls = 0

    async def embed(self, model, texts):
        self.calls += 1
        return [[1.0, 0.0] for _ in texts]


class _Many(_Registry):
    def all(self):
        return [SimpleNamespace(name=name, description=f"{name} tool",
                                definition=lambda name=name: SimpleNamespace(name=name, description=f"{name} tool"))
                for name in ("send_email", "calendar_events", "play_music", "read_file", "find_tools")]


def test_core_extras_offer_the_base_set_alone_and_skip_the_embedding():
    from engine.agents.tool_choice.tool_selector import core_tools, extras_mode

    text = "email the pdf to my calendar contacts and play some music"
    full_client, core_client = _Client(), _Client()
    full = [t.name for t in asyncio.run(ToolSelector(_Many(), full_client, "e").select(text, True))]
    core = [t.name for t in asyncio.run(ToolSelector(_Many(), core_client, "e").select(text, True, extras="core"))]
    assert core == list(core_tools()) and len(full) > len(core) and full[:len(core)] == core
    assert core_client.calls == 0 and full_client.calls >= 1
    coding = [t.name for t in asyncio.run(ToolSelector(_Many(), _Client(), "e").select(text, True, coding=True,
                                                                                        extras="core"))]
    assert coding == list(CODING_TOOLS)
    assert [t.name for t in asyncio.run(ToolSelector(_Many(), _Client(), "e").select(text, True, extras="full"))] == full
    assert [extras_mode(v) for v in ("core", "CORE ", "full", None, "x")] == ["core", "core", "full", "full", "full"]


def test_core_extras_keep_the_chats_list_sticky():
    selector = ToolSelector(_Many(), _Client(), "e")
    first = [t.name for t in asyncio.run(selector.select("send an email", True, conversation_id="c", extras="core"))]
    again = [t.name for t in asyncio.run(selector.select("play music", True, conversation_id="c", extras="core"))]
    assert first == again and set(selector.provenance("c").values()) == {"base"}


def test_turn_extras_switch_from_request_and_setting():
    from engine.agents.chat.turn_phases.tools import _extras_switch

    def services(value):
        return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(tool_extras=value)))

    assert _extras_switch(services("full"), SimpleNamespace(tool_extras=None)) == {}          # the default: as before
    assert _extras_switch(services("full"), SimpleNamespace(tool_extras="core")) == {"extras": "core"}
    assert _extras_switch(services("core"), SimpleNamespace(tool_extras=None)) == {"extras": "core"}
    assert _extras_switch(services("core"), SimpleNamespace(tool_extras="full")) == {}
    assert _extras_switch(services(None), SimpleNamespace()) == {}
