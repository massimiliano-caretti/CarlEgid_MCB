"""
engine/agents/loop/final_rewrites.py with a scripted model (every sentence is invented):

  - a CPU temperature told with no reading -> withdrawn + one note; the second answer, a
    lower one and a load (no possessive, still no reading) -> those sentences removed: ONE answer is saved, with no
    made-up number;
  - an image shown from /a/file/that/does/not/exist.png with no image tool called -> withdrawn, the
    note says the file does not exist and asks for generate_image; ONE answer is saved;
  - an answer that ends at ":" -> withdrawn, the complete one replaces it;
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


HOT = {"message": {"content": "Ciao! Oggi sono lenta, la mia CPU è arrivata a 97°C."}, "done": True}
INVENTED = {"message": {"content": "Perfetto. Adesso sono calma: la CPU è a 58°C, il disco al 30% di carico. "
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
                                         f"![faro]({tmp_path}/lighthouse_draft.png)"}, "done": True}
    honest = {"message": {"content": "Non ho ancora creato l'immagine: la creo adesso se vuoi."}, "done": True}
    events = turn(services, runner, fake, [fake_image, honest], message="mostrami un'immagine di un faro")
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
    """A picture linked in Markdown that no chat holds would never be seen."""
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


def test_a_refused_picture_is_withdrawn_and_generate_image_named(services):
    """An image said to be impossible while generate_image is offered."""
    from engine.agents.loop.capability_check import denied_capabilities

    assert denied_capabilities("Non posso vedere l'immagine che mi hai mandato.") == []     # seeing is another tool
    runner, fake = offline_runner(services, [services.tools.get("generate_image")])
    refusal = {"message": {"content": "Mi dispiace, non posso generare una foto di un vulcano."},
               "done": True}
    done = {"message": {"content": "Il vulcano è pronto."}, "done": True}
    events = turn(services, runner, fake, [refusal, done], message="mandami la foto di un vulcano di notte")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "generate_image" in notes[-1] and "of_yourself" not in notes[-1]
    assert _saved(services, events) == ["Il vulcano è pronto."]


def test_a_side_panel_announced_but_not_shown_is_asked_for(services):
    """A map panel announced with an invented embed link and no show_to_user call."""
    services.settings.agent.deliver_announced = True
    runner, fake = offline_runner(services, [services.tools.get("show_to_user")])
    faked = {"message": {"content": "Ecco un riquadro laterale con Google Maps.\n\n"
                                    "![Museo dei Bottoni](https://www.google.com/maps/embed?pb=!4v1700000000000)"}, "done": True}
    plain = {"message": {"content": "Il museo è in via Larga 1."}, "done": True}
    events = turn(services, runner, fake, [faked, plain], message="apri qui a fianco la mappa del museo")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "show_to_user" in notes[-1] and "google.com/maps/search" in notes[-1]
    assert _saved(services, events) == ["Il museo è in via Larga 1."]


INVENTED_TERMS = {"message": {"content": "Ecco lo schema:\n- **`QRB` (Queue Rate Buffer)**: un componente interno.\n"
                                   "- **`TAV` (Task After Verify)**: indica un controllo."}, "done": True}


def test_an_acronym_expanded_with_no_source_is_withdrawn_and_searched(services):
    """The meaning of an acronym invented: it may be newer than the model."""
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    honest = {"message": {"content": "Non ho trovato cosa significhi QRB: me lo dici?"}, "done": True}
    events = turn(services, runner, fake, [INVENTED_TERMS, honest],
                  message="riassumi lo schema con QRB e TAV, le sigle")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "web_search" in notes[-1] and "EXACTLY as written" in notes[-1] and '"QRB (Queue' in notes[-1]
    assert _saved(services, events) == ["Non ho trovato cosa significhi QRB: me lo dici?"]
    assert _prefix_extensions(fake)


def test_known_guessed_own_or_sourced_terms_are_left_alone(services):
    from types import SimpleNamespace

    from engine.agents.loop.acronym_check import explained, unsourced

    assert explained("etichetta GNN (Graph Neural Network) e la CPU (Central Processing Unit)") == []
    assert explained("`TAV` (forse Task At Value?) e `QRB` (lettere maiuscole, nessuna spiegazione)") == []
    loop = SimpleNamespace(_last_request=([{"role": "user", "content": "spiegami QRB e TAV"}], {}), echo_request="",
                           tool_outputs=["[1] QRB: Queue Rate Buffer, a new framework (2026)"])
    # QRB was found by a search
    assert unsourced(loop, INVENTED_TERMS["message"]["content"]) == [("TAV", "Task After Verify")]
    own = SimpleNamespace(_last_request=([{"role": "user", "content": "come stai?"}], {}), echo_request="",
                          tool_outputs=[])
    assert unsourced(own, INVENTED_TERMS["message"]["content"]) == []                              # not the user's terms: unchecked


def test_asked_what_a_term_is_the_search_comes_first(services, monkeypatch):
    """An unknown acronym explained by a guess; then, told to search, an empty search claimed with no call:
    CarlEgid searches by itself."""
    from engine.tools.framework.base import ToolResult
    from engine.tools.web.web import WebSearchTool

    queries = []

    async def fake_search(self, arguments, context):
        queries.append(arguments.get("query"))
        return ToolResult("[1] Qrb by Northline Labs: a queue model (2026)")

    monkeypatch.setattr(WebSearchTool, "run", fake_search)
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    guess = {"message": {"content": "QRB non è uno standard: la Q potrebbe indicare Queue, un filtro di coda."},
             "done": True}
    claimed = {"message": {"content": "Ho cercato QRB ma non ho trovato nulla: me lo spieghi?"}, "done": True}
    honest = {"message": {"content": "La ricerca trova solo Qrb di Northline Labs: è il tuo QRB?"}, "done": True}
    events = turn(services, runner, fake, [guess, claimed, honest], message="cosa fa QRB e che cosa è?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert any('asks what "QRB" is' in note for note in notes) and "CarlEgid ran web_search itself" in notes[-1]
    assert queries == ["QRB"]
    assert [t for t in _saved(services, events) if t] == ["La ricerca trova solo Qrb di Northline Labs: è il tuo QRB?"]


def test_a_question_about_a_known_term_or_after_a_search_is_left_alone():
    from types import SimpleNamespace

    from engine.agents.loop.acronym_check import asked_term

    def loop(request, log=()):
        return SimpleNamespace(echo_request=request, tool_log=list(log),
                               _last_request=([{"role": "user", "content": request}], {}))

    assert asked_term(loop("che cos'è una GNN?")) == ""
    assert asked_term(loop("cos'è QRB?", [("web_search", {})])) == ""
    assert asked_term(loop("come stai oggi?")) == ""
    assert asked_term(loop("cos'è QRB?")) == "QRB"


def test_an_invented_article_is_withdrawn_and_searched(services):
    """A recent article cited with "[1]" with no tool and no reading."""
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    invented = {"message": {"content": "Ecco un brano di un articolo recente: *\"Le api e la geometria "
                                       "degli alveari\"* [1]. Sostiene che..."}, "done": True}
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
                              tool_outputs=["[1] Bees and hexagons, arXiv 2024 https://arxiv.org/abs/..."],
                              _last_request=([], {}))
    assert note(sourced, "Secondo un articolo del 2024 [1] le api costruiscono esagoni regolari.") == ""


def test_a_find_no_tool_made_is_withdrawn(services):
    """Something said to be found on a subject "asked about before", with no tool and no such request."""
    runner, fake = offline_runner(services, [services.tools.get("web_search")])
    claim = {"message": {"content": "Riordino gli appunti. Ho trovato un'informazione utile su una cosa di cui "
                                    "parlavamo ieri. Vuoi vederla?"}, "done": True}
    plain = {"message": {"content": "Riordino gli appunti. Tu a che punto sei?"}, "done": True}
    events = turn(services, runner, fake, [claim, plain], message="a cosa lavori adesso?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "you found something" in notes[-1]
    assert _saved(services, events) == ["Riordino gli appunti. Tu a che punto sei?"]


@pytest.mark.parametrize("text, hit", [
    ("Le nuvole cambiano in fretta. Uso subito uno strumento per leggere le previsioni di oggi.", True),
    ("Avvio adesso una ricerca sui dati meteo di oggi e di domani.", True),
    ("Quanto al vento: verifico subito i dati attuali per Siena.", True),
    ("I'll search the web for the latest figures.", True),
    ("A Siena oggi ci sono 12 °C e pioggia leggera.", False),
    ("Vuoi che controlli subito le previsioni?", False),                  # a question: the person decides
    ("Ora ti spiego: il modello usa due livelli.\\nIl primo legge, il secondo decide.", False),
])
def test_an_announced_tool_step_is_found(text, hit):
    """An answer that ends by announcing a tool call nobody makes."""
    from engine.agents.loop.common import announced_step

    assert bool(announced_step(text)) is hit


def test_an_announced_step_without_a_call_is_asked_again(services):
    runner, fake = offline_runner(services, [])
    announced = {"message": {"content": "Uso subito uno strumento per leggere le previsioni di oggi."},
                 "done": True}
    answered = {"message": {"content": "Non ho uno strumento per il meteo in questo momento: riprova più tardi."},
                "done": True}
    events = turn(services, runner, fake, [announced, answered], message="che tempo c'è oggi da quelle parti?")
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "you called no tool" in notes[-1]
    assert [t for t in _saved(services, events) if t] == ["Non ho uno strumento per il meteo in questo momento: riprova più tardi."]


def _stub_weather(monkeypatch, services, output="Siena, now: 11.4 °C, wind 5.2 m/s, rain 60%"):
    from engine.tools.framework.base import ToolResult

    calls = []

    async def run(self, arguments, context):
        calls.append(arguments)
        return ToolResult(output)
    monkeypatch.setattr(type(services.tools.get("weather")), "run", run)
    return calls


def test_an_announced_weather_step_is_made_by_carlegid(services, monkeypatch):
    """A search announced while weather is offered: CarlEgid calls it."""
    calls = _stub_weather(monkeypatch, services)
    runner, fake = offline_runner(services, [services.tools.get("weather")])
    announced = {"message": {"content": "Avvio adesso una ricerca sui dati meteo di oggi."}, "done": True}
    answered = {"message": {"content": "Ora a Siena ci sono 11 °C, vento 5 m/s e pioggia al 60%."}, "done": True}
    events = turn(services, runner, fake, [announced, answered], message="che tempo fa oggi da queste parti?")
    assert calls == [{"place": ""}]
    notes = [str(m.get("content")) for m in fake.calls[-1] if str(m.get("content") or "").startswith("[System note]")]
    assert notes and "CarlEgid ran weather itself" in notes[-1]
    assert [t for t in _saved(services, events) if t][-1] == "Ora a Siena ci sono 11 °C, vento 5 m/s e pioggia al 60%."


TABLE = {"message": {"content": "| Ora | Temperatura | Vento |\n|---|---|---|\n| 10:30 | 11°C | 5 m/s |\n"
                                "| 12:00 | 13°C | 8 m/s |"}, "done": True}


def test_invented_weather_values_are_asked_again_then_replaced_by_the_error(services, monkeypatch):
    """When the data cannot be had the answer says the error, never invented values. The weather the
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
    """An excuse given instead of a call: CarlEgid calls the tool itself."""
    calls = _stub_weather(monkeypatch, services)
    runner, fake = offline_runner(services, [services.tools.get("weather")])
    excuse = {"message": {"content": "Non ho letto le previsioni: il processore è troppo caldo per usare gli "
                                     "strumenti."}, "done": True}
    answered = {"message": {"content": "Ora a Siena ci sono 11 °C, vento 5 m/s e pioggia al 60%."}, "done": True}
    events = turn(services, runner, fake, [excuse, answered], message="com'è il tempo stasera da queste parti?")
    assert calls == [{"place": ""}]
    assert [t for t in _saved(services, events) if t][-1] == "Ora a Siena ci sono 11 °C, vento 5 m/s e pioggia al 60%."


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
