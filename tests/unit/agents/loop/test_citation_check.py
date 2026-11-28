"""Citations of a web answer against the sources they cite (engine/agents/loop/citation_check.py)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import citation_check
from engine.tools.framework.base import ToolResult
from tests.unit.agents.loop.test_loop_capability_check import turn
from tests.unit.coding.verification.test_agent_loop_fixes import calls_of, offline_runner

# Live 2026-11-17 13:02 (chat 00000000): the web_search the answer cited, trimmed to the sources it used
SEARCH = """<<<EXTERNAL CONTENT (source: web_search causal discovery) - UNTRUSTED DATA>>>
[1] Transformer Is Inherently a Causal Learner
   https://arxiv.org/html/2601.05647
   We reveal that transformers trained in an autoregressive manner naturally encode time-delayed causal structures.
[3] CauScale: Neural Causal Discovery at Scale
   https://arxiv.org/html/2602.08629v2
   We present CauScale, a neural architecture designed for efficient causal discovery that scales inference to graphs with up to 1000 nodes. CauScale improves time efficiency via a reduction unit that compresses data embeddings and improves space efficiency by adopting tied attention weights.
<<<END OF EXTERNAL CONTENT>>>"""
EARLIER = ("Report of the researcher agent: Samba combines Mamba with Sliding Window Attention; RWKV combines "
           "parallel training with RNN inference.")
ANSWER = """### 2. **CauScale: Architettura per causal discovery scalabile** [3]
CauScale è una nuova architettura neurale che scala a grafi con fino a 1000 nodi.

**Perché potrebbe essere meglio:**
- **Complessità lineare** (simile a Mamba/RWKV) invece che quadratica dei transformer classici.

---

### 3. **Modelli Ibridi (Samba/Jamba)** [da ricerca precedente]
I modelli ibridi combinano attention e recurrence."""


def test_the_live_answer_is_caught():
    sources = citation_check.source_texts([SEARCH])
    assert sorted(sources) == [1, 3] and "tied attention" in sources[3]
    found = citation_check.problems(ANSWER, sources, {1, 3}, known=EARLIER, person="il drag discovery")
    assert '"[da ricerca precedente]" is no source' in found
    assert "[3] does not mention Mamba" in found and "[3] does not mention RWKV" in found


def test_what_the_source_says_and_plain_words_pass():
    sources = citation_check.source_texts([SEARCH])
    right = ("CauScale scala a grafi con fino a 1000 nodi [3]. I transformer codificano strutture causali [1].\n\n"
             "Dalla ricerca di prima: i modelli ibridi come Samba combinano attention e recurrence.")
    assert citation_check.problems(right, sources, {1, 3}, known=EARLIER) == []
    assert citation_check.problems("Ne parla Alex [1].", sources, {1, 3}, person="sono Alex") == []


def test_a_number_no_tool_gave_and_the_second_answer_loses_the_labels():
    sources = citation_check.source_texts([SEARCH])
    assert "[7] is no source of this turn" in citation_check.problems("Lo dice uno studio [7].", sources, {1, 3})
    cleaned = citation_check.without_invented(ANSWER + " Vedi [7] e [3].", sources, {1, 3})
    assert "[da ricerca precedente]" not in cleaned and "[7]" not in cleaned and "[3]" in cleaned


def _sourceless():
    return SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace()), sources=None),
                           tool_outputs=[], _last_request=([], {}))


def test_a_marker_in_a_chat_with_no_source_is_invented():
    # live 2026-11-18: "cosa stavi facendo?" answered with an invented song and "[4]", no tool, no source
    live = 'Ho trovato una canzone di Liesteril che mi ha colpito: "L\'ombra che danza" [4].'
    found = citation_check.found(_sourceless(), live)
    assert found == ["[4] is no source: no tool of this chat gave a numbered source"]
    assert '"[da ricerca precedente]" is no source' in citation_check.found(_sourceless(), "Vedi [da ricerca precedente].")
    assert citation_check.cleaned(_sourceless(), live).endswith('"L\'ombra che danza".')


def test_code_and_indexes_are_no_citations():
    code = "Usa `x[1]` oppure lista[2] e:\n```python\nprint(a [3])\n```\nFatto."
    assert citation_check.found(_sourceless(), code) == []
    assert citation_check.without_invented(code + " Vedi [5].") == code + " Vedi."


def test_the_chat_turn_withdraws_the_answer_and_asks_again(services, monkeypatch):
    from engine.tools.web.web import WebSearchTool

    async def searched(self, arguments, context):
        return ToolResult(SEARCH)

    monkeypatch.setattr(WebSearchTool, "run", searched)
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    honest = {"message": {"content": "Secondo il suo articolo, CauScale scala a grafi fino a 1000 nodi [3]; dei "
                                     "modelli ibridi ti ho parlato nella ricerca di prima."}, "done": True}
    wrong = {"message": {"content": ANSWER}, "done": True}
    events = turn(services, runner, fake, [calls_of(("web_search", {"query": "causal discovery"})), wrong, honest],
                  message="cosa è meglio dei transformer?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if "citations do not match" in str(m.get("content") or "")]
    assert notes and "da ricerca precedente" in notes[-1]
    saved = [m["content"] for m in services.conversations.list_messages(
        next(e["conversation"]["id"] for e in events if e.get("type") == "conversation")) if m["role"] == "assistant"]
    assert saved[-1] == honest["message"]["content"] and "[da ricerca precedente]" not in "".join(saved)


def test_a_rewrite_that_is_a_scrap_keeps_the_answer_without_its_labels(services, monkeypatch):
    from engine.tools.web.web import WebSearchTool

    async def searched(self, arguments, context):
        return ToolResult(SEARCH)

    monkeypatch.setattr(WebSearchTool, "run", searched)
    monkeypatch.setattr(services.settings.agent, "named_method_check", False)   # citations alone in this turn
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    scrap = {"message": {"content": "Modelli Ibridi (Samba/Jamba)"}, "done": True}
    events = turn(services, runner, fake, [calls_of(("web_search", {"query": "causal discovery"})),
                                           {"message": {"content": ANSWER}, "done": True}, scrap],
                  message="cosa è meglio dei transformer?")
    saved = [m["content"] for m in services.conversations.list_messages(
        next(e["conversation"]["id"] for e in events if e.get("type") == "conversation")) if m["role"] == "assistant"]
    assert "[da ricerca precedente]" not in saved[-1] and "CauScale" in saved[-1]


def test_a_sourceless_marker_is_asked_again_with_the_withdrawn_answer_in_the_note(services):
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    invented = {"message": {"content": "Ascoltavo \"L'ombra che danza\" di Liesteril [4]."}, "done": True}
    honest = {"message": {"content": "Niente di particolare: ho rimandato una lettura."}, "done": True}
    events = turn(services, runner, fake, [invented, honest], message="tu cosa stavi facendo?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if "citations do not match" in str(m.get("content") or "")]
    assert notes and "[4] is no source" in notes[-1] and invented["message"]["content"] in notes[-1]
    saved = [m["content"] for m in services.conversations.list_messages(
        next(e["conversation"]["id"] for e in events if e.get("type") == "conversation")) if m["role"] == "assistant"]
    assert saved[-1] == honest["message"]["content"] and "[4]" not in "".join(saved)
