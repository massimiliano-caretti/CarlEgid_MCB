"""Named methods presented as real with nothing behind them (engine/agents/loop/named_method_check.py,
agent.named_method_check; live 2026-11-18: "un nuovo approccio chiamato 'Equitable GNN'", recommended again after a
search that found nothing)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import named_method_check as check
from engine.agents.loop import named_methods

INVENTED = ("C'è un nuovo approccio chiamato \"Equitable GNN\" che cerca di bilanciare il trade-off, ma forse non "
            "risolve tutto. Puoi provare una variante dei Graph Transformer.")
AGAIN = "Ti consiglio di esplorare le architetture **Equitable GNN** o le varianti dei **Graph Transformer**."
SEARCH = ("[1] What Are Graph Neural Networks? | NVIDIA Blogs\n   https://blogs.nvidia.com/x\n   GNNs apply deep "
          "learning to graphs.\n[2] A survey of Graph Transformer models\n   https://arxiv.org/abs/1\n   Graph "
          "Transformer architectures...")


def _loop(request, tool_outputs=(), tool_log=(), history=(), on=True):
    agent = SimpleNamespace(named_method_check=on)
    return SimpleNamespace(
        _services=SimpleNamespace(settings=SimpleNamespace(agent=agent, history=SimpleNamespace(zim_path="")),
                                  tools=None),
        _config=SimpleNamespace(coding=False, stream_to_user=True),
        _ctx=SimpleNamespace(plan_mode=False, restricted=False, delegation_depth=0),
        _tools={"web_search": object()}, echo_request=request, tool_outputs=list(tool_outputs),
        tool_log=list(tool_log), _last_request=(list(history), {}))


def test_names_presented_as_real_and_the_ones_that_are_not():
    assert named_methods.named(INVENTED) == ["Equitable GNN"]                  # "ma forse" after it is no hedge
    assert named_methods.named(AGAIN) == ["Equitable GNN", "Graph Transformer"]
    assert named_methods.named('Forse potremmo chiamarlo "Smooth GNN".') == []      # her idea, said as one
    assert named_methods.named('Una canzone, "L\'ombra che danza", e **Perché potrebbe essere meglio:**') == []
    code = 'Ecco la ricerca:\n```\n{"query": "UK news today", "kind": "news"}\n```\ne `"Fast Graph Net"` in codice.'
    assert named_methods.named(code) == []                                     # code is data, never a claim


def test_an_unbacked_name_gets_a_search_for_it_as_written():
    loop = _loop("un po tutti e tre")
    note = check.note(loop, INVENTED)
    assert '"Equitable GNN"' in note and "EXACTLY as written" in note and "web_search" in note
    assert loop._named_notes == 1


def test_a_name_a_source_holds_or_the_person_said_passes():
    assert check.unbacked(_loop("ok", tool_outputs=[SEARCH]), AGAIN) == ["Equitable GNN"]
    assert check.unbacked(_loop("uso Equitable GNN da mesi"), AGAIN) == ["Graph Transformer"]


def test_after_a_search_that_found_nothing_the_name_is_said_unverified_never_non_existent():
    history = [{"role": "assistant", "content": INVENTED}]
    asked = "equitable? non la conoscevo hai cercato in rete ?"

    def again(text):
        return check.note(_loop(asked, tool_outputs=[SEARCH], tool_log=[("web_search", True)], history=history), text)

    note = again("Ho cercato: ci sono varianti dei Graph Transformer [2].")
    assert note.startswith("[System note] No source confirms \"Equitable GNN\"") and "could not verify" in note
    assert "does not prove" in note and "unless a source says so" in note and "confirmed alternatives" in note
    assert "take back" not in note and "do not recommend" not in note
    unverified = ("Non sono riuscita a verificare Equitable GNN: potrebbe esistere con un altro nome o essere troppo "
                  "recente, quindi quello che ne ho detto non è confermato. I Graph Transformer sono documentati [2].")
    assert again(unverified) == ""
    assert again("I could not verify Equitable GNN; it may be too recent. Graph Transformers are documented [2].") == ""
    assert again("Non ho trovato nessuna fonte su Equitable GNN: mi sono sbagliata. Graph Transformer [2].") == ""
    # a bare denial is no answer to an empty search: nothing proves the name absent
    assert again("Equitable GNN non esiste. Usa i Graph Transformer [2].").startswith("[System note] No source")
    assert again("Equitable GNN does not exist. Use Graph Transformers [2].").startswith("[System note] No source")


def test_unverified_wording_is_read_in_both_languages_and_tied_to_the_name():
    for text in ("Equitable GNN non è verificato.", "Non ho potuto verificare Equitable GNN.",
                 "Equitable GNN: unverified, it may exist under another name.", "Equitable GNN is not verified.",
                 "Su Equitable GNN non ho conferme."):
        assert named_methods.retracted(text, "Equitable GNN"), text
    assert not named_methods.retracted("Equitable GNN è un ottimo metodo. Non ho verificato il meteo.",
                                       "Equitable GNN")         # the doubt is about another sentence


def test_a_name_searched_earlier_in_the_chat_is_said_unverified_when_recommended_again():
    history = [{"role": "assistant", "content": INVENTED},
               {"role": "assistant", "content": "", "tool_calls": [
                   {"function": {"name": "web_search", "arguments": {"query": "Equitable GNN"}}}]},
               {"role": "tool", "content": SEARCH}]
    note = check.note(_loop("consigliami qualcosa per la mia ricerca", history=history), AGAIN)
    assert "No source confirms \"Equitable GNN\"" in note


def test_a_research_question_answered_without_a_search_is_asked_to_search_first():
    request = ("vorrei trovare una nuova architettura GNN che non esiste ancora e che risolve il problema che "
               "affligge tutti i modelli GNN")
    note = check.note(_loop(request), "Quali sono i principali problemi che incontri con i GNN?")
    assert "state of research on GNN" in note and "GNN known limitations survey" in note
    assert check.note(_loop(request, tool_log=[("web_search", True)]), "Ecco i problemi noti [1].") == ""


def test_on_by_default_and_never_in_coding_turns_and_at_most_two_notes():
    assert check.note(_loop("ok", on=False), INVENTED) == ""
    coding = _loop("ok")
    coding._config.coding = True
    assert check.note(coding, INVENTED) == ""
    loop = _loop("ok")
    assert check.note(loop, INVENTED) and check.note(loop, INVENTED) and check.note(loop, INVENTED) == ""
    from engine.core.settings import AgentSettings
    assert AgentSettings().named_method_check is True and AgentSettings().rewrite_keeps_draft is True
