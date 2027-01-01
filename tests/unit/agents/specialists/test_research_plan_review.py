"""
UNS-14: the deep research with a plan to review and allowed / blocked sites.

  - the request field is checked (steps, searches, depth, site patterns) and the sites layer as documented: a run's
    own lists, else the user's saved ones, else the engine-wide ones; the blocked ones always add up;
  - the researcher keeps to the sites where it touches the web (search results, site: searches, links) and records
    what it dropped; a reviewed plan runs its searches as given, with no planning call;
  - deep_research is unchanged by default (no rules, review off: same output, no trace file, no card); with
    agent.research_review_plan on, an interactive web turn ends on the plan card; saved sites leave a trace file;
  - the explicit research turn: "plan" answers with the card and runs nothing, "run" runs the plan inside the sites,
    answers with the report and marks the card it came from.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.agents.specialists import deep_research, research_plan, research_turn
from engine.agents.specialists.deep_research import DeepResearcher, Source
from engine.tools.framework.base import ToolContext, ToolResult
from engine.tools.web.deep_research import DeepResearchTool
from engine.tools.web.site_rules import SiteRules


def run(coroutine):
    return asyncio.run(coroutine)


async def quiet(_text):
    return None


# --------------------------------------------------------------------------- #
# Fakes
# --------------------------------------------------------------------------- #

class FakeConversations:
    def __init__(self):
        self.messages: list[dict] = []

    def add_message(self, conversation_id, role, content, attachments=None, model=None):
        message = {"id": f"m{len(self.messages) + 1}", "role": role, "content": content,
                   "attachments": list(attachments or []), "model": model}
        self.messages.append(message)
        return message

    def list_messages(self, conversation_id):
        return [dict(message) for message in self.messages]

    def set_attachments(self, message_id, attachments):
        next(m for m in self.messages if m["id"] == message_id)["attachments"] = attachments


class FakeDocument:
    async def run(self, arguments, context):
        return ToolResult("document")


def fake_services(tmp_path: Path, review: bool = False, allowed=(), blocked=()):
    agent = SimpleNamespace(max_tool_output_chars=20000, research_review_plan=review,
                            research_allowed_sites=list(allowed), research_blocked_sites=list(blocked))
    settings = SimpleNamespace(agent=agent, paths=SimpleNamespace(data_dir=tmp_path / "data", workspace_dir=tmp_path / "ws"),
                               ollama=SimpleNamespace(default_model="m-default"))
    files = SimpleNamespace(register=lambda cid, path, origin: {"id": path.name, "kind": "file", "path": str(path)})
    return SimpleNamespace(settings=settings, router=None, models=None, ollama=object(), files=files,
                           tools=SimpleNamespace(get=lambda name: FakeDocument()), conversations=FakeConversations())


def tool_context(services, **fields):
    async def emit(event):
        return None
    return ToolContext(conversation_id="c1", model_name="m-chat", services=services, emit=emit, **fields)


@pytest.fixture()
def fake_research(monkeypatch):
    """DeepResearcher.plan / run replaced: what they were given is recorded."""
    calls: dict = {"plan": 0, "runs": []}

    async def plan(self, question):
        calls["plan"] += 1
        return ["first search", "second search"]

    async def fake_run(self, question, progress, queries=None):
        calls["runs"].append({"question": question, "queries": queries, "allow": list(self.sites.allow),
                              "block": list(self.sites.block)})
        self.sites.keep("https://blocked.example/x", "search")
        self.queries_run += list(queries or ["planned"])
        return "# Report\nA claim [1].\n\n## Sources\n1. [A](https://a.example/)\n", [Source(1, "A", "https://a.example/")]

    monkeypatch.setattr(DeepResearcher, "plan", plan)
    monkeypatch.setattr(DeepResearcher, "run", fake_run)
    return calls


# --------------------------------------------------------------------------- #
# The request field and the layers of sites
# --------------------------------------------------------------------------- #

def test_the_request_field_is_checked():
    assert research_plan.clean_request(None) is None
    plan = research_plan.clean_request({"step": "plan", "question": "  why  the sky? "})
    assert plan["step"] == "plan" and plan["question"] == "why the sky?" and plan["allow_sites"] is None
    ran = research_plan.clean_request({"step": "run", "queries": [" a ", "a", "", "b"] + [f"q{n}" for n in range(20)],
                                       "depth": "deep", "allow_sites": "https://www.Example.com/", "block_sites": [],
                                       "edited": True, "card_id": "card-1;drop"})
    assert ran["queries"][:2] == ["a", "b"] and len(ran["queries"]) == research_plan.MAX_QUERIES
    assert ran["allow_sites"] == ["example.com"] and ran["block_sites"] == [] and ran["card_id"] == "card-1drop"
    for bad in ({"step": "go"}, {"step": "run"}, {"step": "plan", "depth": "huge"}, {"step": "plan", "allow_sites": "a b?"},
                {"step": "plan", "block_sites": 3}, "plan"):
        with pytest.raises(ValueError):
            research_plan.clean_request(bad)


def test_the_sites_layer_as_documented(tmp_path):
    services = fake_services(tmp_path, allowed=["engine.org"], blocked=["bad.org"])
    settings = services.settings
    rules = research_plan.effective_rules(settings, "u1")
    assert (rules.allow, rules.block) == (["engine.org"], ["bad.org"])
    research_plan.save_sites(settings, "u1", ["mine.org"], ["spam.org"])
    assert research_plan.saved_sites(settings, "u1") == {"allow": ["mine.org"], "block": ["spam.org"]}
    rules = research_plan.effective_rules(settings, "u1")
    assert (rules.allow, rules.block) == (["mine.org"], ["bad.org", "spam.org"])
    rules = research_plan.effective_rules(settings, "u1", allow=[], block=["x.org"])     # the run's own lists
    assert (rules.allow, rules.block) == ([], ["bad.org", "x.org"])                       # the engine's block stays
    assert research_plan.saved_sites(settings, "u2") is None                              # per user
    assert research_plan.sites_file(settings, "../evil").parent == Path(settings.paths.data_dir) / "research_sites"


def test_the_default_settings_have_no_rules_and_no_review(tmp_path):
    from engine.core.settings.agent import AgentSettings

    settings = SimpleNamespace(agent=AgentSettings(), paths=SimpleNamespace(data_dir=tmp_path))
    assert research_plan.effective_rules(settings, None).empty and not research_plan.review_enabled(settings)


# --------------------------------------------------------------------------- #
# The researcher inside the sites
# --------------------------------------------------------------------------- #

def test_search_results_outside_the_sites_are_dropped_and_traced(monkeypatch):
    sent = []

    def search(query, kind, count):
        sent.append(query)
        return [{"url": "https://a.org/1", "title": "1"}, {"url": "https://x.a.org/2", "title": "2"},
                {"url": "https://other.net/3", "title": "3"}]

    monkeypatch.setattr(deep_research, "search_with_ddgs", search)
    researcher = DeepResearcher(SimpleNamespace(), "m", sites=SiteRules(allow=["a.org", "*.b.org"], block=["x.a.org"]))
    results = run(researcher.gather_results(["q1", "q2"]))
    assert sorted(sent) == ["q1 site:a.org", "q2 site:a.org"] and researcher.queries_run == sent
    assert [r["url"] for r in results] == ["https://a.org/1"]
    assert {(d["url"], d["reason"]) for d in researcher.sites.dropped} == {
        ("https://x.a.org/2", "blocked: x.a.org"), ("https://other.net/3", "not in the allowed sites")}


def test_without_rules_the_searches_are_the_queries(monkeypatch):
    sent = []
    monkeypatch.setattr(deep_research, "search_with_ddgs", lambda q, kind, count: sent.append(q) or [])
    researcher = DeepResearcher(SimpleNamespace(), "m")
    assert run(researcher.gather_results(["q1", "q2"])) == [] and sorted(sent) == ["q1", "q2"]
    assert researcher.sites.dropped_count == 0


def test_a_reviewed_plan_runs_its_searches_without_planning(monkeypatch):
    researcher = DeepResearcher(SimpleNamespace(), "m")
    asked, gathered = [], []

    async def ask(prompt, temperature=0.2):
        asked.append(prompt)
        return "# Report" if prompt.startswith("Write a RESEARCH REPORT") else "- fact"

    async def gather(queries, seen=None, limit=None):
        gathered.append(list(queries))
        return [{"url": "https://a.example/1", "title": "A"}]

    async def fetch(client, url):
        return "T", "text " * 100

    monkeypatch.setattr(researcher, "_ask", ask)
    monkeypatch.setattr(researcher, "gather_results", gather)
    monkeypatch.setattr(DeepResearcher, "fetch", staticmethod(fetch))
    report, sources = run(researcher.run("q?", quiet, queries=["mine 2", "mine 1"]))
    assert gathered == [["mine 2", "mine 1"]] and not any(p.startswith("You have to plan") for p in asked)
    assert report.startswith("# Report") and len(sources) == 1


def test_followed_links_keep_to_the_sites(monkeypatch):
    researcher = DeepResearcher(SimpleNamespace(), "m", depth="deep", sites=SiteRules(block=["evil.example"]))
    fetched = []

    async def ask(prompt, temperature=0.2):
        if prompt.startswith("You have to plan"):
            return '{"queries": ["battery"]}'
        return "# Report" if prompt.startswith("Write a RESEARCH REPORT") else '{"queries": []}' \
            if prompt.startswith("Research question (today") else "- fact"

    async def gather(queries, seen=None, limit=None):
        return [{"url": "https://good.example/1", "title": "A"}] if queries == ["battery"] else []

    async def fetch_page(client, url):
        fetched.append(url)
        return "T", "battery chemistry " * 40, [("Battery chemistry", "https://evil.example/battery-chemistry"),
                                                ("Battery chemistry more", "https://good.example/battery-chemistry")]

    monkeypatch.setattr(researcher, "_ask", ask)
    monkeypatch.setattr(researcher, "gather_results", gather)
    monkeypatch.setattr(DeepResearcher, "fetch_page", staticmethod(fetch_page))
    run(researcher.run("battery chemistry?", quiet))
    assert "https://good.example/battery-chemistry" in fetched and "https://evil.example/battery-chemistry" not in fetched
    assert researcher.sites.dropped == [{"url": "https://evil.example/battery-chemistry", "stage": "link",
                                         "reason": "blocked: evil.example"}]


# --------------------------------------------------------------------------- #
# The deep_research tool
# --------------------------------------------------------------------------- #

def test_the_tool_is_unchanged_by_default(tmp_path, fake_research):
    services = fake_services(tmp_path)
    context = tool_context(services, interactive=True)
    result = run(DeepResearchTool().run({"question": "Why?"}, context))
    assert result.ok and not result.cards and not result.end_turn
    assert result.output.startswith("Report completed with 1 sources. Files: ") and "dropped" not in result.output
    assert fake_research["runs"][0]["queries"] is None and fake_research["plan"] == 0
    assert not list((context.workspace / "outputs").glob("*.trace.json"))
    schema = json.dumps(DeepResearchTool().schema(), ensure_ascii=False)        # byte-identical to G:001.0504's
    assert hashlib.sha256(schema.encode()).hexdigest()[:12] == "24d715669baf"


def test_review_on_ends_an_interactive_web_turn_on_the_plan_card(tmp_path, fake_research):
    services = fake_services(tmp_path, review=True, blocked=["bad.org"])
    result = run(DeepResearchTool().run({"question": "Why?"}, tool_context(services, interactive=True)))
    assert result.end_turn and result.end_text == "🔎 Why?" and not fake_research["runs"]
    card = result.cards[0]
    assert card["kind"] == "research_plan" and card["queries"] == ["first search", "second search"]
    assert card["engine_blocked"] == ["bad.org"] and card["block_sites"] == [] and card["status"] == "pending"
    assert "Nothing has run yet" in result.output
    for context in (tool_context(services, interactive=False), tool_context(services, interactive=True, client="vscode"),
                    tool_context(services, interactive=True, delegation_depth=1)):
        assert not run(DeepResearchTool().run({"question": "Why?"}, context)).end_turn   # no card there: it runs


def test_saved_sites_apply_to_the_models_research_with_a_trace(tmp_path, fake_research):
    services = fake_services(tmp_path)
    research_plan.save_sites(services.settings, "u1", [], ["blocked.example"])
    context = tool_context(services, user_id="u1")
    result = run(DeepResearchTool().run({"question": "Why?"}, context))
    assert fake_research["runs"][0]["block"] == ["blocked.example"]
    assert "1 results outside the research's sites were dropped (trace: " in result.output
    trace = json.loads(next((context.workspace / "outputs").glob("*.trace.json")).read_text())
    assert trace["plan"] == {"source": "model", "edited": False} and trace["sites"]["dropped_count"] == 1
    assert trace["sources"] == [{"number": 1, "title": "A", "url": "https://a.example/"}]


# --------------------------------------------------------------------------- #
# The explicit research turn
# --------------------------------------------------------------------------- #

def fake_runner(services):
    recorded = []

    def record(request, conversation_id):
        recorded.append(request.message)
        services.conversations.add_message(conversation_id, "user", request.message)
        return request.message
    return SimpleNamespace(_services=services, _record_user_message=record, recorded=recorded)


def turn_request(**fields):
    base = dict(message="Why is the sky blue?", model="auto", regenerate=False, edit_message_id=None, resume=False,
                user_id="u1", restricted=False, language="it", effort="normal", temporary=False, freeze_memory=False)
    return SimpleNamespace(**{**base, **fields})


def test_the_plan_step_answers_with_the_card_and_runs_nothing(tmp_path, fake_research):
    services = fake_services(tmp_path)
    runner, emitted = fake_runner(services), []

    async def emit(event):
        emitted.append(event)

    research = research_plan.clean_request({"step": "plan", "block_sites": ["spam.org"]})
    assert run(research_turn.run_if_requested(runner, turn_request(research=research), {"id": "c1"}, emit))
    answer = services.conversations.messages[-1]
    card = answer["attachments"][0]
    assert answer["role"] == "assistant" and answer["content"].startswith("[Research plan] 2 searches planned for: Why")
    assert card["kind"] == "research_plan" and card["question"] == "Why is the sky blue?" and card["block_sites"] == ["spam.org"]
    assert fake_research["plan"] == 1 and not fake_research["runs"] and runner.recorded == ["Why is the sky blue?"]


def test_the_run_step_runs_the_plan_inside_the_sites_and_marks_the_card(tmp_path, fake_research):
    services = fake_services(tmp_path, blocked=["bad.org"])
    services.conversations.add_message("c1", "assistant", "[Research plan] ...",
                                       attachments=[{"id": "card1", "kind": "research_plan", "status": "pending"}])
    runner = fake_runner(services)

    async def emit(event):
        return None

    research = research_plan.clean_request({"step": "run", "question": "Why is the sky blue?", "queries": ["b", "a"],
                                            "allow_sites": ["science.org"], "block_sites": [], "edited": True,
                                            "card_id": "card1"})
    assert run(research_turn.run_if_requested(runner, turn_request(research=research), {"id": "c1"}, emit))
    assert fake_research["runs"] == [{"question": "Why is the sky blue?", "queries": ["b", "a"], "allow": ["science.org"],
                                      "block": ["bad.org"]}]
    assert fake_research["plan"] == 0
    assert services.conversations.messages[0]["attachments"][0]["status"] == "ran"
    answer = services.conversations.messages[-1]
    assert answer["content"].startswith("# Report") and "1 results outside the research's sites" in answer["content"]
    names = [item["id"] for item in answer["attachments"]]
    assert any(name.endswith(".md") for name in names) and any(name.endswith(".trace.json") for name in names)
    trace = json.loads(next((tmp_path / "ws" / "c1" / "outputs").glob("*.trace.json")).read_text())
    assert trace["plan"] == {"queries": ["b", "a"], "edited": True, "source": "user"}
    assert trace["searches_sent"] == ["b", "a"] and trace["sites"]["allow"] == ["science.org"]


@pytest.mark.parametrize("fields", [{"research": None}, {"regenerate": True}, {"edit_message_id": "m1"}, {"resume": True}])
def test_other_turns_are_left_alone(tmp_path, fields):
    services = fake_services(tmp_path)
    research = {"research": research_plan.clean_request({"step": "plan"})}

    async def emit(event):
        return None

    request = turn_request(**{**research, **fields})
    assert not run(research_turn.run_if_requested(fake_runner(services), request, {"id": "c1"}, emit))
    assert services.conversations.messages == []
