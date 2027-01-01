"""Named methods presented as real with nothing behind them (engine/agents/loop/named_method_check.py,
agent.named_method_check: an invented method recommended again after a
search that found nothing)."""

from __future__ import annotations

from types import SimpleNamespace

from engine.agents.loop import named_method_check as check
from engine.agents.loop import named_methods

INVENTED = ("Da poco c'è una tecnica chiamata \"Striped RNN\" che promette meno rumore, ma forse da sola è "
            "poca cosa. Puoi partire da una versione dei Random Forest.")
AGAIN = "Per cominciare vanno bene le reti **Striped RNN** o le versioni dei **Random Forest**."
SEARCH = ("[1] What Are Recurrent Networks? | Example Blog\n   https://example.org/x\n   RNNs read long "
          "series of numbers.\n[2] A survey of Random Forest models\n   https://example.org/abs/1\n   Random "
          "Forest variants...")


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
    assert named_methods.named(INVENTED) == ["Striped RNN"]                  # "ma forse" after it is no hedge
    assert named_methods.named(AGAIN) == ["Striped RNN", "Random Forest"]
    assert named_methods.named('Forse potremmo chiamarlo "Smooth RNN".') == []      # its own idea, said as one
    assert named_methods.named('Una canzone, "Il treno di carta", e **Perché potrebbe essere meglio:**') == []
    code = 'Ecco la ricerca:\n```\n{"query": "UK news today", "kind": "news"}\n```\ne `"Fast Graph Net"` in codice.'
    assert named_methods.named(code) == []                                     # code is data, never a claim


def test_an_unbacked_name_gets_a_search_for_it_as_written():
    loop = _loop("un po di tutto")
    note = check.note(loop, INVENTED)
    assert '"Striped RNN"' in note and "EXACTLY as written" in note and "web_search" in note
    assert loop._named_notes == 1


def test_a_name_a_source_holds_or_the_person_said_passes():
    assert check.unbacked(_loop("ok", tool_outputs=[SEARCH]), AGAIN) == ["Striped RNN"]
    assert check.unbacked(_loop("uso Striped RNN da mesi"), AGAIN) == ["Random Forest"]


def test_after_a_search_that_found_nothing_the_name_is_said_unverified_never_non_existent():
    history = [{"role": "assistant", "content": INVENTED}]
    asked = "striped? non mi risulta l'hai cercata online ?"

    def again(text):
        return check.note(_loop(asked, tool_outputs=[SEARCH], tool_log=[("web_search", True)], history=history), text)

    note = again("Ho cercato: ci sono versioni dei Random Forest [2].")
    assert note.startswith("[System note] No source confirms \"Striped RNN\"") and "could not verify" in note
    assert "does not prove" in note and "unless a source says so" in note and "confirmed alternatives" in note
    assert "take back" not in note and "do not recommend" not in note
    unverified = ("Non ho potuto verificare Striped RNN: può darsi che abbia un altro nome o che sia troppo "
                  "nuova, quindi la mia frase resta senza conferme. I Random Forest sono documentati [2].")
    assert again(unverified) == ""
    assert again("I could not verify Striped RNN; it may be too recent. Random Forests are documented [2].") == ""
    assert again("Nessuna fonte parla di Striped RNN: errore mio. Random Forest [2].") == ""
    # a bare denial is no answer to an empty search: nothing proves the name absent
    assert again("Striped RNN non esiste. Usa i Random Forest [2].").startswith("[System note] No source")
    assert again("Striped RNN does not exist. Use Random Forests [2].").startswith("[System note] No source")


def test_unverified_wording_is_read_in_both_languages_and_tied_to_the_name():
    for text in ("Striped RNN non è verificato.", "Non ho potuto verificare Striped RNN.",
                 "Striped RNN: unverified, it may exist under another name.", "Striped RNN is not verified.",
                 "Su Striped RNN non ho conferme."):
        assert named_methods.retracted(text, "Striped RNN"), text
    assert not named_methods.retracted("Striped RNN è un ottimo metodo. Non ho verificato il meteo.",
                                       "Striped RNN")         # the doubt is about another sentence


def test_a_name_searched_earlier_in_the_chat_is_said_unverified_when_recommended_again():
    history = [{"role": "assistant", "content": INVENTED},
               {"role": "assistant", "content": "", "tool_calls": [
                   {"function": {"name": "web_search", "arguments": {"query": "Striped RNN"}}}]},
               {"role": "tool", "content": SEARCH}]
    note = check.note(_loop("suggeriscimi qualcosa per il corso", history=history), AGAIN)
    assert "No source confirms \"Striped RNN\"" in note


def test_a_research_question_answered_without_a_search_is_asked_to_search_first():
    request = ("aiutami a inventare una nuova architettura RNN che nessuno ha ancora proposto, adatta a serie "
               "temporali molto lunghe")
    note = check.note(_loop(request), "Da quale difetto delle RNN vuoi partire?")
    assert "state of research on RNN" in note and "RNN known limitations survey" in note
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
