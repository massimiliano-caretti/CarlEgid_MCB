"""
A chat's tool list survives an engine restart (engine/agents/tool_choice/tool_list_state.py,
agent.tool_list_survives_restart).

  - the selector's sticky list and the find_tools tools are saved and read back by a new selector (a restart): the
    first turn after it offers what it would have offered without the restart;
  - the order of the chat's last request (tool_stability) is read back too;
  - without a store (off): memory only, as before; an unreadable file is a new chat.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.prompts.prompt_state import PromptStateStore
from engine.agents.tool_choice import tool_list_state
from engine.agents.tool_choice import tool_stability as S
from engine.agents.tool_choice.tool_selector import ToolSelector

BASE = ["find_tools", "read_file", "web_search"]


class _Registry:
    def get(self, name):
        return None


@pytest.fixture(autouse=True)
def clean_lists():
    S.forget()
    yield
    S.forget()


def selector(store=None) -> ToolSelector:
    chosen = ToolSelector(_Registry(), None, "embed")
    chosen.state_store = store
    return chosen


def test_the_sticky_list_and_find_tools_survive_a_restart(tmp_path):
    store = PromptStateStore(tmp_path)
    before = selector(store)
    before._sticky_selection("c", BASE + ["calendar_add_event"], essential=set(BASE), base_size=len(BASE))
    before.remember_enabled("c", ["transcribe_audio"])
    after = selector(store)                                   # a new process: nothing in memory
    offered = after._sticky_selection("c", BASE, essential=set(BASE), base_size=len(BASE))
    assert offered == BASE + ["calendar_add_event", "transcribe_audio"]
    assert after._enabled["c"] == ["transcribe_audio"]


def test_without_a_store_the_lists_stay_in_memory(tmp_path):
    before = selector()
    before._sticky_selection("c", BASE + ["calendar_add_event"], essential=set(BASE), base_size=len(BASE))
    assert not (tmp_path / "prompt_state").exists()
    assert selector()._sticky_selection("c", BASE, essential=set(BASE), base_size=len(BASE)) == BASE


def test_the_order_of_the_last_request_survives_a_restart(tmp_path):
    store = PromptStateStore(tmp_path)
    on = SimpleNamespace(agent=SimpleNamespace(stable_tool_set=True))
    S.remember(on, "c", ["web_search", "read_file", "find_tools"], store)
    S.forget()                                                 # the restart
    tools = [SimpleNamespace(name=name) for name in BASE]
    assert [t.name for t in S.stable_order(on, "c", tools, store)] == ["web_search", "read_file", "find_tools"]
    assert [t.name for t in S.stable_order(on, "c", tools)] == ["web_search", "read_file", "find_tools"]  # now in memory


def test_an_unreadable_file_is_a_new_chat(tmp_path):
    store = PromptStateStore(tmp_path)
    tool_list_state.save(store, "c", sticky=["a"])
    path = next((tmp_path / "prompt_state").rglob("tools.json"))
    path.write_text("{not json", encoding="utf-8")
    assert tool_list_state.load(store, "c") == {}
    assert tool_list_state.load(None, "c") == {} and tool_list_state.enabled(SimpleNamespace()) is True
