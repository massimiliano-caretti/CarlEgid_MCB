"""
A live fact is read on a page by the harness (engine/agents/loop/live_pages.py, search_guard.py), with fake tools.
The live cases, replayed with invented places: an airport-train turn of 2026-10-31 (15 near-identical searches, 13
without the airport, no page opened) and a local-train turn of 2026-10-28 (typo in the query, a PDF never opened).
"""

from __future__ import annotations

import asyncio
from io import BytesIO
from types import SimpleNamespace

from engine.agents.loop import live_pages, search_guard
from engine.agents.loop.search_guard import corrected_query, query_tokens, route_endpoints, similarity
from engine.tools.framework.base import ToolResult
from engine.tools.web import page_reading
from engine.tools.web.web import FetchWebpageTool, WebSearchTool, saved_page_output

HEATHROW = "trains Oxford to Heathrow Airport 12-13 today with fares"
OPERATOR = "https://www.gwr.com/train-times/oxford-to-heathrow-airport"
RESULTS = ("[1] Oxford to Heathrow cheap trains\n   https://www.rome2rio.com/s/Oxford/Heathrow\n   Compare routes\n"
           "[2] Trains from Oxford to Heathrow Airport\n   " + OPERATOR + "\n   Prices from 9.50\n"
           "[3] Oxford Heathrow train\n   https://www.thetrainline.com/train-times/oxford-to-heathrow\n   Cheap\n"
           "[4] National Rail\n   https://www.nationalrail.co.uk/\n   Journey planner")
PAGE = "<<<EXTERNAL CONTENT (fetch_webpage)\nThe first train departs Oxford at 04:45.\n" + "x" * 300 + "\nfrom £9.50\n"
DRIFT = ["trains Oxford to Heathrow Airport today", "Oxford Heathrow Airport trains today",
         "Oxford to Paddington train times today", "GWR Oxford Paddington fares",
         "Oxford Paddington trains 12:00", "train times Oxford 12-13", "let me fetch the timetable"]


def result_list(*items):
    return [{"title": title, "url": url, "snippet": snippet} for title, url, snippet in items]


def test_route_endpoints_of_the_real_requests():
    assert route_endpoints(HEATHROW) == ["Oxford", "Heathrow Airport"]
    assert route_endpoints("treni da Pisa a Pontedera domani mattina") == ["Pisa", "Pontedera"]
    assert route_endpoints("voli tra Roma e Milano oggi") == ["Roma", "Milano"]
    assert route_endpoints("come torno a bologna da pisa in treno") == ["pisa", "bologna"]
    assert route_endpoints("what are the opening hours of the museum") == []
    assert route_endpoints("ho un treno da prendere") == []


def test_query_gets_both_endpoints_and_the_typo_is_replaced():
    assert corrected_query("orari treni Pisa Pontedra", ["Pisa", "Pontedera"]) == (
        "orari treni Pisa Pontedera", ["Pontedera"])
    fixed, missing = corrected_query("Oxford to Paddington trains", ["Oxford", "Heathrow Airport"])
    assert fixed.endswith("Heathrow Airport") and missing == ["Heathrow Airport"]
    assert corrected_query("Oxford Heathrow trains", ["Oxford", "Heathrow Airport"])[1] == []   # "Airport" is generic


def test_near_identical_queries_are_the_same_and_different_ones_are_not():
    same = similarity(query_tokens(DRIFT[0]), query_tokens(DRIFT[1]))
    assert same >= search_guard.SAME_QUERY
    assert similarity(query_tokens("treni Pisa Bologna oggi"), query_tokens("il treno da Pisa a Bologna")) >= 0.7
    assert similarity(query_tokens("trains Oxford London"), query_tokens("opening hours British Museum")) == 0


def test_choice_prefers_the_operator_and_leaves_the_aggregators():
    results = [dict(zip(("title", "url", "snippet"), line)) for line in live_pages.RESULT.findall(RESULTS)]
    places, terms = ["Oxford", "Heathrow Airport"], ("oxford", "heathrow", "trains")
    assert live_pages.choose(results, places, terms, set(), False)[0] == OPERATOR
    assert not any("rome2rio" in url or "trainline" in url for url in live_pages.choose(results, places, terms, set(), True))
    junk = [item for item in results if "rome2rio" in item["url"]]
    assert live_pages.choose(junk, places, terms, set(), False) == []                # wait for a better one
    assert live_pages.choose(junk, places, terms, set(), True) == [junk[0]["url"]]   # nothing else at the last chance


def test_have_list_separates_what_was_read_from_what_is_missing():
    state = search_guard.SearchState()
    state.pages = {OPERATOR + "?x=1": (True, PAGE),
                   "https://www.thetrainline.com/a": (False, "the page answered HTTP 403")}
    loop = SimpleNamespace(_search_state=state, echo_request=HEATHROW, _config=SimpleNamespace(coding=False))
    have = live_pages.have_list(loop)
    assert "gwr.com/train-times/oxford-to-heathrow-airport: 04:45, £9.50" in have and "x=1" not in have
    assert "Could not read: thetrainline.com/a (HTTP 403)" in have
    assert "Not found on any page: times between 12 and 13" in have and "prices" not in have.split("Not found")[1]
    state.pages[OPERATOR + "?x=1"] = (True, PAGE + "dep 12:14\n")
    assert "Not found" not in live_pages.have_list(loop)


def test_excerpt_keeps_values_and_terms_and_leaves_the_rest_out():
    page = ("# T\n\nSource: u\nRetrieved: 2026-10-31 06:09\n\nCookies and menus\n## What time is the first train?\n"
            "The first train departs at 04:45.\nFrom Oxford to Heathrow\nnothing here\n\n## Links\n- [Heathrow](u)\n")
    text = page_reading.excerpt(page, ("heathrow",))
    assert "06:09" not in text and "Cookies" not in text and "nothing here" not in text and "[Heathrow]" not in text
    assert text.splitlines() == ["## What time is the first train?", "The first train departs at 04:45.",
                                 "From Oxford to Heathrow"]
    assert page_reading.excerpt(page, ()) == ""
    with page_reading.focus(["oxford"]):
        output = saved_page_output(SimpleNamespace(), "", "http://u", page, "H\n")
    assert output.startswith("H\n## What time") and "[Lines about the request, of 13]" in output


def test_a_pdf_page_is_read_and_a_broken_one_is_not():
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    buffer = BytesIO()
    writer.write(buffer)
    assert page_reading.pdf_text(buffer.getvalue()) == ("", "")                  # no text in it: the usual refusal
    assert page_reading.pdf_text(b"not a pdf") == ("", "")
    assert page_reading.is_pdf("application/pdf", "http://a/b") and page_reading.is_pdf("", "http://a/orario.PDF")


def test_a_pdf_with_text_becomes_a_saved_page():
    stream = b"BT /F1 12 Tf 10 50 Td (Pisa 21:28 Pontedera 21:55) Tj ET"
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 300 100]/Contents 4 0 R"
               b"/Resources<</Font<</F1<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>>>>>>>",
               b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream)]
    data = b"%PDF-1.4\n" + b"".join(b"%d 0 obj%s endobj\n" % (n + 1, body) for n, body in enumerate(objects))
    data += b"trailer<</Root 1 0 R/Size 5>>\nstartxref\n0\n%%EOF\n"
    title, text = page_reading.pdf_text(data)
    assert "21:28" in text
    context = SimpleNamespace(conversation_id="", services=SimpleNamespace(
        sources=SimpleNamespace(for_conversation=lambda c: SimpleNamespace(register=lambda *a, **k: 7)),
        settings=SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=5000))))
    assert "SOURCE [7]" in page_reading.text_page(title, text, "http://a/o.pdf", context).output


# --------------------------------------------------------------------------- #
# ChatRunner: a model that only ever searches, real loop, fake tools
# --------------------------------------------------------------------------- #

def heathrow_turn(services, tmp_path, monkeypatch, request=HEATHROW, queries=DRIFT, page=PAGE, fetch_status=None,
                  final="", max_steps=12):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_workflow_examples import MODEL, call, make_project, runner_with_small_model
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    runner, fake, _ = runner_with_small_model(services, make_project(tmp_path), enabled=False)
    searched, opened, order = [], [], []

    async def search(self, arguments, context):
        searched.append(arguments["query"])
        order.append("search")
        return ToolResult(RESULTS)

    async def fetch(self, arguments, context):
        opened.append(arguments)
        order.append("fetch")
        return ToolResult.failure(fetch_status) if fetch_status else ToolResult(page)

    async def select(*args, **kwargs):
        return [services.tools.get(name) for name in ("web_search", "fetch_webpage")]

    monkeypatch.setattr(WebSearchTool, "run", search)
    monkeypatch.setattr(FetchWebpageTool, "run", fetch)
    services.tool_selector.select = select
    services.settings.agent.max_steps = max_steps
    for name in ("web_search", "fetch_webpage"):
        services.permissions.set_policy(name, "auto")
    conversation = services.conversations.create_conversation(model=MODEL)
    fake.scripts = [call("web_search", query=query) for query in queries]
    if final:
        fake.scripts.append({"message": {"content": final}, "done": True})
    closing: list[str] = []

    async def chat(model, messages, **kwargs):
        closing.append(str(messages[-1].get("content") or ""))
        return {"content": "Closing answer."}

    services.ollama.chat = chat
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=request,
                                                                  model=MODEL, language="en", verification="off"))))
    return SimpleNamespace(searched=searched, opened=opened, order=order, requests=fake.calls, events=events, closing=closing)


def test_the_heathrow_turn_reads_a_page_and_stops_searching(services, tmp_path, monkeypatch):
    turn = heathrow_turn(services, tmp_path, monkeypatch)
    assert turn.order[:2] == ["search", "fetch"]                                 # read after the first search
    assert turn.opened[0]["url"] == OPERATOR and all("rome2rio" not in item["url"] for item in turn.opened)
    assert len(turn.searched) <= 3                                               # at most three reach the network
    assert all("Oxford" in query and "Heathrow" in query for query in turn.searched)
    second_request = str(turn.requests[1])
    assert "04:45" in second_request and "[Pages read]" in second_request and "Not found on any page" in second_request
    outputs = [e for e in turn.events if e.get("type") == "tool_result" or e.get("event") == "tool_result"]
    assert any("no more web searches" in str(item) for item in outputs)
    last = turn.requests[-1]
    assert sum("same result and no new search" in str(message) for message in last) >= 1


def test_search_leaves_the_offered_tools_after_the_first_refusal(services, tmp_path, monkeypatch):
    offered = []
    from tests.unit.agents.chat import test_workflow_examples as workflow
    original = workflow.ScriptedModel.chat_stream

    def spy(self, model, messages, tools=None, **kwargs):
        offered.append([tool["function"]["name"] for tool in tools or []])
        return original(self, model, messages, tools=tools, **kwargs)

    monkeypatch.setattr(workflow.ScriptedModel, "chat_stream", spy)
    heathrow_turn(services, tmp_path, monkeypatch)
    assert "web_search" in offered[0] and "web_search" not in offered[-1] and "fetch_webpage" in offered[-1]


def test_step_limit_closing_answer_gets_the_list(services, tmp_path, monkeypatch):
    turn = heathrow_turn(services, tmp_path, monkeypatch, max_steps=3)
    assert any("Verified, read on the page:" in text and "gwr.com" in text for text in turn.closing)
    assert any(e.get("content") == "Closing answer." or "Closing answer." in str(e) for e in turn.events)


def test_a_turn_without_a_live_fact_opens_nothing_but_keeps_the_limit(services, tmp_path, monkeypatch):
    turn = heathrow_turn(services, tmp_path, monkeypatch, request="who wrote the Divine Comedy",
                         queries=[f"topic number {n} {'word' * n}" for n in range(1, 6)], final="Dante.")
    assert turn.opened == [] and len(turn.searched) == 3


def test_a_blocked_page_does_not_stop_the_turn_and_is_said(services, tmp_path, monkeypatch):
    turn = heathrow_turn(services, tmp_path, monkeypatch, fetch_status="the page answered HTTP 403; try view_webpage")
    assert len(turn.opened) >= 1 and "Could not read" in str(turn.requests[1])


def test_a_denied_read_is_not_asked_again(services, tmp_path, monkeypatch):
    from engine.agents.loop.tools import ToolExecutionMixin

    original = ToolExecutionMixin._run_tool_safely
    seen = []

    async def deny(self, call):
        if call["name"] == "fetch_webpage":
            seen.append(call["arguments"]["url"])
            return ToolResult.failure("the user DENIED the permission"), True
        return await original(self, call)

    monkeypatch.setattr(ToolExecutionMixin, "_run_tool_safely", deny)
    heathrow_turn(services, tmp_path, monkeypatch)
    assert len(seen) <= live_pages.PAGES_PER_ROUND                               # one round: no second batch of dialogs


def test_blocked_goes_to_view_webpage_and_a_js_shell_to_the_render():
    calls = []
    state = search_guard.SearchState(pages={"http://a/1": (False, "the page answered HTTP 403")})
    loop = SimpleNamespace(_ctx=SimpleNamespace(restricted=False), _tools={"view_webpage": 1}, _hidden_tools={})
    calls.append(live_pages._browser_call(loop, state, "trains", ["http://a/1"]))
    assert calls[0]["name"] == "view_webpage" and live_pages._browser_call(loop, state, "t", ["http://a/1"]) is None
    state = search_guard.SearchState(pages={"http://a/2": (True, "SOURCE [1]\nTITLE: x\nLoading...")})
    call = live_pages._browser_call(loop, state, "trains", ["http://a/2"])
    assert call["name"] == "fetch_webpage" and call["arguments"]["render_javascript"] is True
    loop._ctx.restricted = True
    state.browser_used = False
    assert live_pages._browser_call(loop, state, "trains", ["http://a/2"]) is None      # network users: no browser


def test_guard_off_changes_nothing(tmp_path):
    loop = SimpleNamespace(_config=SimpleNamespace(stream_to_user=True, coding=False),
                           _services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(chat_search_limit=0))))
    call = {"id": "1", "name": "web_search", "arguments": {"query": "a"}}
    assert search_guard.intercept(loop, call) is None and not hasattr(loop, "_search_state")
