"""
fetch_webpage(question=...) (engine/tools/web/page_question.py, T5) and run_shell's timeout_s (T4):

  - with a question the result is the page's answer, its source number and the saved full text, never the page;
  - the model failing or answering nothing = the plain page result; without a question nothing changes;
  - the page budget follows the context window within its bounds; timeout_s is clamped, junk = the setting.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.tools.code.execution import call_timeout
from engine.tools.web import page_question as pq

HTML = "<html><head><title>Docs</title></head><body><h1>Install</h1><p>Run pip install widget==2.1 first.</p></body></html>"


def context(reply):
    sources = SimpleNamespace(register=lambda url, title, read=True: 3)
    calls = []

    async def chat(model, messages, think=None, options=None):
        calls.append(messages[0]["content"])
        if isinstance(reply, Exception):
            raise reply
        return {"content": reply}

    async def get(name):
        return None
    services = SimpleNamespace(
        sources=SimpleNamespace(for_conversation=lambda cid: sources), ollama=SimpleNamespace(chat=chat),
        models=SimpleNamespace(get=get), settings=SimpleNamespace(agent=SimpleNamespace(max_tool_output_chars=12000)))
    return SimpleNamespace(services=services, conversation_id="c1", model_name="m"), calls


def run(html, arguments, ctx, monkeypatch):
    import engine.tools.web.web as web
    monkeypatch.setattr(web, "save_page_markdown", lambda *a, **k: "/tmp/page.md")
    plain = lambda html, url, arguments, context: "PLAIN PAGE"          # noqa: E731
    return asyncio.run(pq.page_result(plain, html, "https://x.org/docs", arguments, ctx))


def test_a_question_gets_the_answer_not_the_page(monkeypatch):
    ctx, calls = context("<think>hm</think>Install it with `pip install widget==2.1`.")
    result = run(HTML, {"question": "How do I install it?"}, ctx, monkeypatch)
    assert result.output.startswith("SOURCE [3]\nTITLE: Docs") and "pip install widget==2.1" in result.output
    assert "<think>" not in result.output and "/tmp/page.md" in result.output
    assert "How do I install it?" in calls[0] and "Run pip install widget==2.1 first." in calls[0]


def test_no_answer_or_no_question_is_the_plain_page(monkeypatch):
    for reply in ("", RuntimeError("down")):
        ctx, _ = context(reply)
        assert run(HTML, {"question": "How?"}, ctx, monkeypatch) == "PLAIN PAGE"
    ctx, calls = context("unused")
    assert run(HTML, {}, ctx, monkeypatch) == "PLAIN PAGE" and calls == []


def test_budgets_and_timeouts():
    assert pq.page_budget(1000) == pq.MIN_PAGE_CHARS and pq.page_budget(10**7) == pq.MAX_PAGE_CHARS
    assert pq.page_budget(32768) == int(32768 * 3 * pq.PAGE_SHARE)
    assert call_timeout({}, 600) == 600 and call_timeout({"timeout_s": "x"}, 600) == 600
    assert call_timeout({"timeout_s": 1}, 600) == 5 and call_timeout({"timeout_s": 99999}, 600) == 3600
    assert call_timeout({"timeout_s": 1200}, 600) == 1200
