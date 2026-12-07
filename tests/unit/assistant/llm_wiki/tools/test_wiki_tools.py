"""
The wiki's tools (engine/assistant/llm_wiki/tools, register.py): registered only with llm_wiki.enabled (off, the
registry, the keyword offers and the MCP server's list are unchanged), canonical definitions with clean schemas and
annotations, whose wiki a turn uses (the owner's; an account's own only with user_wikis; a network turn of another
account refused), the four tools end to end, and `carlegid mcp-serve`'s list with the switch on.
"""

from __future__ import annotations

import asyncio
import re
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator

from engine.assistant.llm_wiki import layout, register
from engine.core.settings.llm_wiki import LlmWikiSettings
from engine.integrations import mcp_server
from engine.tools.framework.base import ToolContext
from tests.unit.tools.framework.test_tool_descriptions import findings_of

NAMES = ["wiki_read", "wiki_search", "wiki_add", "wiki_check"]


class Registry:
    def __init__(self):
        self.tools = {}

    def get(self, name):
        return self.tools.get(name)

    def register(self, tool):
        self.tools[tool.name] = tool


class Selector:
    def __init__(self):
        self.added = []

    def add_keyword_tools(self, pattern, names):
        self.added.append((pattern, names))


class Permissions:
    def __init__(self):
        self.policies = {}

    def set_default_policy(self, name, policy):
        self.policies.setdefault(name, policy)


class Users:
    def __init__(self, role):
        self.role = role

    def get(self, user_id):
        return {"id": user_id, "role": self.role}


@pytest.fixture(autouse=True)
def _fresh_wikis():
    layout.forget_all()
    yield
    layout.forget_all()


def services(tmp_path, role="admin", **options):
    wiki = LlmWikiSettings(**{"enabled": True, **options})
    settings = SimpleNamespace(llm_wiki=wiki, paths=SimpleNamespace(data_dir=tmp_path), integrations={})
    return SimpleNamespace(settings=settings, tools=Registry(), tool_selector=Selector(), users=Users(role),
                           permissions=Permissions())


def run(svc, name, arguments, restricted=False, user_id="u1", model="qwen3.5:9b"):
    async def emit(event):
        return None

    context = ToolContext(conversation_id="c1", model_name=model, services=svc, emit=emit, user_id=user_id,
                          restricted=restricted)
    tool = svc.tools.get(name) or {tool.name: tool for tool in register.tools()}[name]
    return asyncio.run(tool.run(arguments, context))


# --------------------------------------------------------------------------- #
# Off and on
# --------------------------------------------------------------------------- #

def test_off_nothing_is_registered_offered_or_served(tmp_path):
    svc = services(tmp_path, enabled=False)
    assert register.register_llm_wiki_tools(svc) is False
    assert svc.tools.tools == {} and svc.tool_selector.added == [] and svc.permissions.policies == {}
    assert register.mcp_tools(svc) == {}
    assert not any(name.startswith("wiki_") for name in mcp_server.exposed_tools(svc))
    assert not (tmp_path / layout.FOLDER).exists()


def test_on_four_keyword_tools_with_canonical_definitions(tmp_path):
    svc = services(tmp_path)
    assert register.register_llm_wiki_tools(svc) is True
    assert list(svc.tools.tools) == NAMES
    assert svc.tool_selector.added == [(register.KEYWORDS, tuple(NAMES))]
    assert svc.permissions.policies == register.POLICIES
    pattern = re.compile(register.KEYWORDS)
    assert pattern.search("cerca nella wiki") and pattern.search("aggiorna la base di conoscenza")
    assert not pattern.search("wikipedia says")
    for tool in svc.tools.tools.values():
        definition = tool.definition()
        descriptor = definition.to_mcp()
        Draft202012Validator.check_schema(descriptor["inputSchema"])
        assert findings_of(definition) == set(), tool.name
        assert tool.keyword_only and descriptor["annotations"]["openWorldHint"] is False
        assert descriptor["annotations"]["readOnlyHint"] is (tool.name != "wiki_add")
    assert svc.tools.get("wiki_add").definition().to_mcp()["annotations"]["destructiveHint"] is False


def test_mcp_serve_lists_the_wiki_tools_only_as_the_settings_say(tmp_path):
    svc = services(tmp_path)
    assert "wiki_add" not in mcp_server.exposed_tools(svc)        # writes: only when allow_modifying names it
    svc.settings.integrations["mcp_serve"] = {"allow_modifying": ["wiki_add"]}
    offered = mcp_server.exposed_tools(svc)
    assert [name for name in offered if name.startswith("wiki_")] == ["wiki_read", "wiki_search", "wiki_check",
                                                                      "wiki_add"]
    assert {d["name"] for d in mcp_server.describe(offered)} >= set(NAMES)
    off = services(tmp_path, mcp_add=False)
    off.settings.integrations["mcp_serve"] = {"allow_modifying": ["wiki_add"]}
    assert "wiki_add" not in mcp_server.exposed_tools(off)
    assert not any(name.startswith("wiki_") for name in mcp_server.exposed_tools(services(tmp_path, mcp_serve=False)))


# --------------------------------------------------------------------------- #
# Whose wiki
# --------------------------------------------------------------------------- #

def test_the_owner_uses_main_other_accounts_only_with_user_wikis(tmp_path):
    owner = services(tmp_path)
    assert run(owner, "wiki_add", {"kind": "source", "title": "N", "text": "t"}).ok
    assert (tmp_path / "llm_wiki" / "main" / "sources" / "n.md").exists()
    member = services(tmp_path, role="user")
    refused = run(member, "wiki_search", {"query": "t"})
    assert not refused.ok and "user_wikis" in refused.output
    network_owner = run(owner, "wiki_read", {"name": "SCHEMA"}, restricted=True)
    assert not network_owner.ok                                     # a network turn is never the owner's
    own = services(tmp_path, role="user", user_wikis=True)
    assert run(own, "wiki_add", {"kind": "source", "title": "Mine", "text": "x"}, user_id="u/../2").ok
    assert (tmp_path / "llm_wiki" / "users" / "u_.._2" / "sources" / "mine.md").exists()


# --------------------------------------------------------------------------- #
# The four tools end to end
# --------------------------------------------------------------------------- #

def test_add_search_read_answer_and_check(tmp_path):
    svc = services(tmp_path)
    register.register_llm_wiki_tools(svc)
    added = run(svc, "wiki_add", {"kind": "source", "title": "Darwin bio", "text": "Darwin was born in 1809."})
    assert added.ok and "`darwin-bio`" in added.output
    refused = run(svc, "wiki_add", {"kind": "entity", "title": "Charles Darwin", "text": "x"})
    assert not refused.ok and "rests on" in refused.output
    page = run(svc, "wiki_add", {"kind": "entity", "title": "Charles Darwin", "sources": ["darwin-bio"],
                                 "text": "Naturalist, born in 1809. See [[Evolution]].", "author": "MainProfile"})
    assert page.ok and "revision 1, written by qwen3.5:9b" in page.output and "evolution" in page.output
    assert run(svc, "wiki_search", {"query": "naturalist"}).output.startswith("1 pages")
    read = run(svc, "wiki_read", {"name": "Charles Darwin"}).output
    assert "model: qwen3.5:9b" in read and "by: MainProfile/u1" in read
    conflict = run(svc, "wiki_add", {"kind": "entity", "title": "Charles Darwin", "sources": ["darwin-bio"],
                                     "text": "Rewritten.", "expected_revision": 0})
    assert not conflict.ok and "revision 1" in conflict.output
    answer = run(svc, "wiki_add", {"kind": "answer", "title": "When was Darwin born?", "text": "1810",
                                   "pages": ["charles-darwin"], "model": "claude-client"})
    assert answer.ok and "claude-client" in answer.output
    assert "Darwin was born in 1809." in run(svc, "wiki_read", {"name": "source:darwin-bio"}).output
    assert not run(svc, "wiki_read", {"name": "nothing here"}).ok
    report = run(svc, "wiki_check", {}).output
    assert "contradictions 0" in report and "gaps 1" in report and '"missing": "evolution"' in report
    assert "unsourced 1" in report                                  # the answer rests on a page only


def test_check_records_contradictions_in_the_corrections_registry_only_when_asked(tmp_path, monkeypatch):
    from engine.assistant.corrections import registry

    recorded = []
    monkeypatch.setattr(registry, "record", lambda kind, source, *rest: recorded.append((kind, source)))
    for record_corrections in (False, True):
        layout.forget_all()
        svc = services(tmp_path / str(record_corrections), record_corrections=record_corrections)
        run(svc, "wiki_add", {"kind": "source", "title": "A", "text": "a"})
        run(svc, "wiki_add", {"kind": "entity", "title": "X", "text": "## Facts\n- born: 1800", "sources": ["a"]})
        run(svc, "wiki_add", {"kind": "entity", "title": "Y", "text": "## Facts\n- [[X]] born: 1801",
                              "sources": ["a"]})
        assert "contradictions 1" in run(svc, "wiki_check", {"sections": ["contradictions"]}).output
    assert recorded == [("wiki_contradiction", "wiki")]


def test_rebuild_through_wiki_add_with_the_turns_model(tmp_path):
    asked = []

    class Ollama:
        async def chat(self, model, messages, tools=None, think=None, *rest, **kwargs):
            asked.append((model, think, messages[1]["content"]))
            if model == "down":
                raise ConnectionError("no server")
            return {"content": "Rebuilt from the bio. Born in 1809.\n\n## Facts\n- born: 1809"}

    svc = services(tmp_path)
    svc.ollama = Ollama()
    svc.settings.ollama = SimpleNamespace(default_model="default:1b")
    run(svc, "wiki_add", {"kind": "source", "title": "Darwin bio", "text": "Darwin was born in 1809."})
    run(svc, "wiki_add", {"kind": "entity", "title": "Charles Darwin", "sources": ["darwin-bio"], "text": "Drifted."})
    assert not run(svc, "wiki_add", {"kind": "entity", "title": "No text"}).ok              # text needed but for rebuild
    done = run(svc, "wiki_add", {"kind": "rebuild", "title": "Charles Darwin"})
    assert done.ok and "rebuilt from its sources darwin-bio (revision 2, written by qwen3.5:9b" in done.output
    assert asked[0][:2] == ("qwen3.5:9b", False) and "Drifted." not in asked[0][2]
    assert "Rebuilt from the bio" in run(svc, "wiki_read", {"name": "Charles Darwin"}).output
    assert "written by default:1b" in run(svc, "wiki_add", {"kind": "rebuild", "title": "Charles Darwin"}, model="").output
    failed = run(svc, "wiki_add", {"kind": "rebuild", "title": "Charles Darwin", "model": "down"})
    assert not failed.ok and "did not answer (ConnectionError)" in failed.output
    assert not run(svc, "wiki_add", {"kind": "rebuild", "title": "Missing page"}).ok
