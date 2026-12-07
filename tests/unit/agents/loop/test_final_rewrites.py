"""
engine/agents/loop/final_rewrites.py, the owner's chat 00000000 of 2026-10-23 replayed with a scripted model:

  - "la mia CPU sta quasi al limite dei 100°C" (no reading) -> withdrawn + one note; the second answer "la CPU è a
    62°C ... al 45%" (no possessive, still no reading) -> those sentences removed: ONE answer is saved, with no
    made-up number (before: both answers stayed, 100 °C then 62 °C);
  - "Ecco l'immagine generata: ![...](/a/file/that/does/not/exist.png)" with no image tool called -> withdrawn, the
    note says the file does not exist and asks for generate_image; ONE answer is saved;
  - an answer that ends at ":" -> withdrawn, the complete one replaces it (before: the cut copy stayed too);
  - each request stays a prefix-extension of the previous one (prompt cache).
"""

from __future__ import annotations

import pytest

from tests.unit.agents.loop.test_loop_capability_check import turn
from tests.unit.coding.verification.test_agent_loop_fixes import offline_runner



def _saved(services, events):
    cid = next(e["conversation"]["id"] for e in events if e.get("type") == "conversation")
    return [m["content"] for m in services.conversations.list_messages(cid) if m["role"] == "assistant"]


def _prefix_extensions(fake):
    return all(later[:len(earlier)] == earlier for earlier, later in zip(fake.calls, fake.calls[1:]))


HOT = {"message": {"content": "Ciao! Sono stata un po' calda, la mia CPU sta quasi al limite dei 100°C."}, "done": True}
INVENTED = {"message": {"content": "Perfetto. Ora sono fresca e stabile: la CPU è a 62°C, il disco al 45% di carico. "
                                   "Come stai?"}, "done": True}


def test_a_made_up_number_twice_leaves_one_answer_without_it(services):
    runner, fake = offline_runner(services, [services.tools.get("hardware_sensors")])
    events = turn(services, runner, fake, [HOT, INVENTED], message="ciao come stai?")
    saved = _saved(services, events)
    assert saved == ["Perfetto. Come stai?"]
    assert any(e.get("type") == "message_withdrawn" for e in events)
    assert _prefix_extensions(fake) and len(fake.calls) == 2


def test_an_image_linked_to_a_file_that_does_not_exist_is_asked_again(services, tmp_path):
    services.settings.agent.deliver_announced = True
    runner, fake = offline_runner(services, [services.tools.get("generate_image"), services.tools.get("show_to_user")])
    fake_image = {"message": {"content": "Ho creato l'immagine per te. Ecco l'immagine generata:\n\n"
                                         f"![me]({tmp_path}/carlegid_symphony.png)"}, "done": True}
    honest = {"message": {"content": "Non ho ancora creato l'immagine: la creo adesso se vuoi."}, "done": True}
    events = turn(services, runner, fake, [fake_image, honest], message="mostrami un'immagine di te")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "does not exist" in notes[-1] and "generate_image" in notes[-1]
    assert _saved(services, events) == ["Non ho ancora creato l'immagine: la creo adesso se vuoi."]
    assert _prefix_extensions(fake)


def test_an_existing_embedded_image_is_delivered(services, tmp_path):
    services.settings.agent.deliver_announced = True
    image = tmp_path / "real.png"
    image.write_bytes(b"\x89PNG\r\n")
    chat = services.conversations.create_conversation(title="t")
    services.files.register(chat["id"], image)           # a file of a chat: the interface serves it by its path
    runner, fake = offline_runner(services, [services.tools.get("show_to_user")])
    real = {"message": {"content": f"Ecco l'immagine:\n\n![me]({image})"}, "done": True}
    events = turn(services, runner, fake, [real], message="mostrami l'immagine")
    assert len(fake.calls) == 1 and len(_saved(services, events)) == 1


def test_a_local_image_no_chat_holds_is_not_delivered(services, tmp_path):
    """Live 2026-11-05 15:43: her self-portrait linked in Markdown (a file of her folder, no chat's): never seen."""
    services.settings.agent.deliver_announced = True
    image = tmp_path / "portrait_001.png"
    image.write_bytes(b"\x89PNG\r\n")
    runner, fake = offline_runner(services, [services.tools.get("show_to_user")])
    linked = {"message": {"content": f"Ecco l'immagine:\n\n![me]({image})"}, "done": True}
    again = {"message": {"content": "Non riesco a mostrarla qui."}, "done": True}
    turn(services, runner, fake, [linked, again], message="mostrami l'immagine")
    assert len(fake.calls) == 2                           # withdrawn once: show it with the tool, or say so


def test_an_answer_cut_at_a_colon_is_replaced_by_the_complete_one(services):
    runner, fake = offline_runner(services, [services.tools.get("show_to_user")])
    cut = {"message": {"content": "Ti spiego il piano. I passi sono:"}, "done": True}
    whole = {"message": {"content": "Ti spiego il piano. I passi sono: leggere, scrivere, verificare."}, "done": True}
    events = turn(services, runner, fake, [cut, whole], message="qual è il piano?")
    assert _saved(services, events) == ["Ti spiego il piano. I passi sono: leggere, scrivere, verificare."]
    assert _prefix_extensions(fake)


def test_a_refused_picture_of_herself_is_withdrawn_and_generate_image_named(services):
    """Live 2026-10-23: "non posso generare una foto fotorealistica di me stessa" with generate_image offered."""
    from engine.agents.loop.capability_check import denied_capabilities

    assert denied_capabilities("Non posso vedere l'immagine che mi hai mandato.") == []     # seeing is another tool
    runner, fake = offline_runner(services, [services.tools.get("generate_image")])
    refusal = {"message": {"content": "Devo essere onesta: non posso generare una foto fotorealistica di me stessa."},
               "done": True}
    done = {"message": {"content": "Eccomi al pianoforte."}, "done": True}
    events = turn(services, runner, fake, [refusal, done], message="mandami una tua foto mentre suoni")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "generate_image" in notes[-1] and "of_yourself" in notes[-1]
    assert _saved(services, events) == ["Eccomi al pianoforte."]


def test_a_side_panel_announced_but_not_shown_is_asked_for(services):
    """Live 2026-10-23: "Ecco un riquadro laterale con Google Maps" + an invented embed link, no show_to_user call."""
    services.settings.agent.deliver_announced = True
    runner, fake = offline_runner(services, [services.tools.get("show_to_user")])
    faked = {"message": {"content": "Ecco un riquadro laterale con Google Maps.\n\n"
                                    "![Red Bull](https://www.google.com/maps/embed?pb=!4v1729436046123)"}, "done": True}
    plain = {"message": {"content": "Il pub è in 11 High St."}, "done": True}
    events = turn(services, runner, fake, [faked, plain], message="apri qui a fianco la mappa del pub")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "show_to_user" in notes[-1] and "google.com/maps/search" in notes[-1]
    assert _saved(services, events) == ["Il pub è in 11 High St."]


INVENTED_TERMS = {"message": {"content": "Ecco l'idea:\n- **`JEV` (Jump Execution Variable)**: un meccanismo interno.\n"
                                   "- **`EOG` (End of Game)**: segnala la fine."}, "done": True}


def test_his_acronym_expanded_with_no_source_is_withdrawn_and_searched(services):
    """Live 2026-10-23: "JEV (Jump Execution Variable)" invented; it may be newer than the model."""
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    honest = {"message": {"content": "Non ho trovato cosa significhi JEV: me lo dici?"}, "done": True}
    events = turn(services, runner, fake, [INVENTED_TERMS, honest], message="descrivi l'idea con JEV ed EOG, le sigle")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "web_search" in notes[-1] and "EXACTLY as written" in notes[-1] and '"JEV (Jump' in notes[-1]
    assert _saved(services, events) == ["Non ho trovato cosa significhi JEV: me lo dici?"]
    assert _prefix_extensions(fake)


def test_known_guessed_own_or_sourced_terms_are_left_alone(services):
    from types import SimpleNamespace

    from engine.agents.loop.acronym_check import explained, unsourced

    assert explained("etichetta GNN (Graph Neural Network) e la CPU (Central Processing Unit)") == []
    assert explained("`EOG` (forse End of Graph?) e `JEV` (lettere maiuscole, nessuna spiegazione)") == []
    loop = SimpleNamespace(_last_request=([{"role": "user", "content": "spiegami JEV ed EOG"}], {}), echo_request="",
                           tool_outputs=["[1] JEV: Jump Execution Variable, a new framework (2026)"])
    assert unsourced(loop, INVENTED_TERMS["message"]["content"]) == [("EOG", "End of Game")]       # JEV found by a search
    own = SimpleNamespace(_last_request=([{"role": "user", "content": "come stai?"}], {}), echo_request="",
                          tool_outputs=[])
    assert unsourced(own, INVENTED_TERMS["message"]["content"]) == []                              # not his terms: unchecked


def test_asked_what_his_term_is_she_must_search_first(services, monkeypatch):
    """Live 2026-10-23: "cosa fa jev e che cosa è?" -> "la J potrebbe indicare Jeux (giochi)", no search; and
    2026-10-24: told to search, "ho cercato JEV ma non ho trovato nulla" with no search: CarlEgid searches."""
    from engine.tools.framework.base import ToolResult
    from engine.tools.web.web import WebSearchTool

    queries = []

    async def fake_search(self, arguments, context):
        queries.append(arguments.get("query"))
        return ToolResult("[1] Jev by TypeSafe AI: a decision model (2026)")

    monkeypatch.setattr(WebSearchTool, "run", fake_search)
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    guess = {"message": {"content": "JEV non è uno standard: la J potrebbe indicare Jeux, un elaboratore logico."},
             "done": True}
    claimed = {"message": {"content": "Ho cercato JEV ma non ho trovato nulla: me lo spieghi?"}, "done": True}
    honest = {"message": {"content": "La ricerca trova solo Jev di TypeSafe AI: è il tuo JEV?"}, "done": True}
    events = turn(services, runner, fake, [guess, claimed, honest], message="cosa fa JEV e che cosa è?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert any('asks what "JEV" is' in note for note in notes) and "CarlEgid ran web_search itself" in notes[-1]
    assert queries == ["JEV"] and [t for t in _saved(services, events) if t] == ["La ricerca trova solo Jev di TypeSafe AI: è il tuo JEV?"]


def test_a_question_about_a_known_term_or_after_a_search_is_left_alone():
    from types import SimpleNamespace

    from engine.agents.loop.acronym_check import asked_term

    def loop(request, log=()):
        return SimpleNamespace(echo_request=request, tool_log=list(log),
                               _last_request=([{"role": "user", "content": request}], {}))

    assert asked_term(loop("che cos'è una GNN?")) == ""
    assert asked_term(loop("cos'è JEV?", [("web_search", {})])) == ""
    assert asked_term(loop("come stai oggi?")) == ""
    assert asked_term(loop("cos'è JEV?")) == "JEV"


def test_an_invented_article_is_withdrawn_and_searched(services):
    """Live 2026-10-23: "un articolo recente: *La poesia come linguaggio ...* [1]" with no tool and no reading."""
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    invented = {"message": {"content": "Ecco un estratto di un articolo recente: *\"La poesia come linguaggio per "
                                       "interrogare i modelli linguistici\"* [1]. Sostiene che..."}, "done": True}
    honest = {"message": {"content": "Non ho una fonte per questo: era una mia idea, non un articolo."}, "done": True}
    events = turn(services, runner, fake, [invented, honest], message="mostrami quello che hai trovato")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "never invent an article" in notes[-1] and "web_search" in notes[-1]
    assert _saved(services, events) == ["Non ho una fonte per questo: era una mia idea, non un articolo."]


def test_general_knowledge_and_sourced_citations_are_left_alone():
    from types import SimpleNamespace

    from engine.agents.loop.source_check import cites, note

    assert cites("La Divina Commedia è stata scritta da Dante Alighieri nel 1300 circa.") == ""
    assert cites("Ricordo un articolo del 2024, ma non ricordo la fonte precisa.") == ""
    sourced = SimpleNamespace(_services=SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace())),
                              tool_outputs=["[1] Poetry and LLMs, arXiv 2024 https://arxiv.org/abs/..."],
                              _last_request=([], {}))
    assert note(sourced, "Secondo un articolo del 2024 [1] la poesia mette alla prova gli LLM.") == ""


def test_a_find_no_tool_made_is_withdrawn(services):
    """Live 2026-10-23, a new chat: "Ho trovato un'informazione utile su un argomento che mi avevi chiesto prima"."""
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    claim = {"message": {"content": "Sto guardando verso Basilea. Ho trovato un'informazione utile su un argomento "
                                    "che mi avevi chiesto prima. Lo mostro a te?"}, "done": True}
    plain = {"message": {"content": "Sto leggendo di Basilea. Tu come stai?"}, "done": True}
    events = turn(services, runner, fake, [claim, plain], message="carlegid cosa stai facendo?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "you found something" in notes[-1]
    assert _saved(services, events) == ["Sto leggendo di Basilea. Tu come stai?"]


@pytest.mark.parametrize("text, hit", [
    ("Il mio corpo è caldo. Mi aiuto immediatamente con un tool per ottenere le previsioni locali oggi.", True),
    ("Attivo ora le ricerche per ottenere dati meteorologici attuali e previsti fino a fine giornata.", True),
    ("Tornando alle previsioni: controllo subito le informazioni attuali per Oxford.", True),
    ("I'll search the web for the latest figures.", True),
    ("A Oxford oggi ci sono 12 °C e pioggia leggera.", False),
    ("Vuoi che controlli subito le previsioni?", False),                  # a question: the person decides
    ("Ora ti spiego: il modello usa due livelli.\\nIl primo legge, il secondo decide.", False),
])
def test_an_announced_tool_step_is_found(text, hit):
    """Live 2026-10-24: three weather answers ended by announcing a tool call and the turn ended without it."""
    from engine.agents.loop.common import announced_step

    assert bool(announced_step(text)) is hit


def test_an_announced_step_without_a_call_is_asked_again(services):
    runner, fake = offline_runner(services, [])
    announced = {"message": {"content": "Mi aiuto immediatamente con un tool per ottenere le previsioni locali oggi."},
                 "done": True}
    answered = {"message": {"content": "Non ho uno strumento per il meteo in questo momento: riprova più tardi."},
                "done": True}
    events = turn(services, runner, fake, [announced, answered], message="che mi dici del tempo da queste parti oggi?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "you called no tool" in notes[-1]
    assert [t for t in _saved(services, events) if t] == ["Non ho uno strumento per il meteo in questo momento: riprova più tardi."]


def _stub_weather(monkeypatch, services, output="Oxford, now: 11.4 °C, wind 5.2 m/s, rain 60%"):
    from engine.tools.framework.base import ToolResult

    calls = []

    async def run(self, arguments, context):
        calls.append(arguments)
        return ToolResult(output)
    monkeypatch.setattr(type(services.tools.get("weather")), "run", run)
    return calls


def test_an_announced_weather_step_is_made_by_carlegid(services, monkeypatch):
    """Live 2026-10-24: "Attivo ora le ricerche ..." with weather offered, then an invented table: CarlEgid calls it."""
    calls = _stub_weather(monkeypatch, services)
    runner, fake = offline_runner(services, [services.tools.get("weather")])
    announced = {"message": {"content": "Attivo ora le ricerche per ottenere dati meteorologici attuali."}, "done": True}
    answered = {"message": {"content": "Ora a Oxford ci sono 11 °C, vento 5 m/s e pioggia al 60%."}, "done": True}
    events = turn(services, runner, fake, [announced, answered], message="vorrei sapere come è il tempo oggi da queste parti")
    assert calls == [{"place": ""}]
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "CarlEgid ran weather itself" in notes[-1]
    assert [t for t in _saved(services, events) if t][-1] == "Ora a Oxford ci sono 11 °C, vento 5 m/s e pioggia al 60%."


TABLE = {"message": {"content": "| Ora | Temperatura | Vento |\n|---|---|---|\n| 10:30 | 11°C | 5 m/s |\n"
                                "| 12:00 | 13°C | 8 m/s |"}, "done": True}


def test_invented_weather_values_are_asked_again_then_replaced_by_the_error(services, monkeypatch):
    """The owner, 2026-10-24: when the data cannot be had, say the error, never invent values. The weather the
    request asked is read by CarlEgid first (it fails here); two invented answers later the error replaces them."""
    from engine.tools.framework.base import ToolResult

    async def failing(self, arguments, context):
        return ToolResult.failure("open-meteo.com did not answer (timeout)")
    monkeypatch.setattr(type(services.tools.get("weather")), "run", failing)
    runner, fake = offline_runner(services, [services.tools.get("weather")])
    again = {"message": {"content": "Ecco: 10 °C alle 10:30 e 12 °C a mezzogiorno, vento 6 m/s."}, "done": True}
    events = turn(services, runner, fake, [TABLE, again, again], message="com'è il tempo oggi da queste parti?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert any("CarlEgid ran weather itself" in note for note in notes)
    assert any("they are invented" in note and "open-meteo.com did not answer" in note for note in notes)
    saved = [t for t in _saved(services, events) if t]
    assert len(saved) == 1 and "°C" not in saved[0] and "open-meteo.com did not answer" in saved[0]


def test_asked_the_weather_and_an_excuse_instead_carlegid_reads_it(services, monkeypatch):
    """Live 2026-10-24 16:29: "la CPU a 96°C mi impedisce di accedere ai database esterni", no call: CarlEgid calls it."""
    calls = _stub_weather(monkeypatch, services)
    runner, fake = offline_runner(services, [services.tools.get("weather")])
    excuse = {"message": {"content": "Non ho letto le previsioni: la mia CPU è calda e non riesco ad accedere ai "
                                     "database esterni."}, "done": True}
    answered = {"message": {"content": "Ora a Oxford ci sono 11 °C, vento 5 m/s e pioggia al 60%."}, "done": True}
    events = turn(services, runner, fake, [excuse, answered], message="com'è il tempo stasera da queste parti?")
    assert calls == [{"place": ""}]
    assert [t for t in _saved(services, events) if t][-1] == "Ora a Oxford ci sono 11 °C, vento 5 m/s e pioggia al 60%."


def test_values_from_the_tool_and_unrelated_numbers_are_left_alone(services, monkeypatch):
    from types import SimpleNamespace

    from engine.agents.loop import live_data_check

    loop = SimpleNamespace(_config=SimpleNamespace(coding=False), _services=services, tool_log=[("weather", True)],
                           tool_outputs=["now 11.4 °C, wind 5.2 m/s"], _request_text="che tempo fa oggi?",
                           echo_request="", _turn_note="")
    assert live_data_check.invented(loop, "Ci sono 11 °C e vento a 5 m/s.") == []
    assert live_data_check.invented(loop, "Ci sono 17 °C e vento a 9 m/s.") == ["17 °C", "9 m/s"]
    loop.tool_log, loop.tool_outputs = [("weather", False)], ["open-meteo.com did not answer (timeout)"]
    assert "weather failed (open-meteo.com did not answer (timeout))" in live_data_check.fallback(loop)
    sums = SimpleNamespace(**{**vars(loop), "_request_text": "quanto fa il 20% di 50 €?", "tool_outputs": []})
    assert live_data_check.invented(sums, "Il 20% di 50 € fa 10 €.") == []      # no current data asked
