"""
Faithful news (engine/assistant/faithful_news.py, engine/tools/artifacts/news_check.py): an AppliCE made from the news
says only what the headlines say: no headline given another meaning, no protest or accusation added to a report.
The headlines are made up.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.assistant import faithful_news as fn
from engine.tools.artifacts import news_check

HEADLINES = [
    fn.Headline("Biblioteca chiusa per lavori: perché l&#8217;apertura della sala grande slitta a maggio",
                "Quotidiano Uno", "2026-11-20 08:10", "https://example.org/citta/1"),
    fn.Headline("Tre quintali di pane sfornati, la farina locale finita, la coda fino al ponte: Parma, il forno cresce",
                "Gazzetta Due", "2026-11-20 08:05", "https://example.org/mercato/2"),
    fn.Headline("Neve fresca sui passi sopra Trento: chiuse due strade e riaperti tre rifugi",
                "Cronaca Tre", "2026-11-20 08:00", "https://example.org/strade/3"),
]


def test_a_line_that_embellishes_a_headline_becomes_the_headline():
    text = ("- **Parma, protesta al forno**: tre quintali di pane sfornati e farina locale finita; la coda culmina con "
            "una protesta e l'accusa contro il panettiere. Gazzetta Due [2].")
    new, changes = fn.faithful(text, HEADLINES)
    assert new == "- " + HEADLINES[1].line()
    assert "accusa" in changes[0] and "replaced" in changes[0]


def test_a_distorted_line_is_set_back_to_its_headline():
    text = "- **La biblioteca non ha trovato i soldi per la sala grande**: il Comune di Siena è fermo su tutto. [1]"
    new, changes = fn.faithful(text, HEADLINES)
    assert new.startswith("- **Biblioteca chiusa per lavori: perché l’apertura")   # entity decoded
    assert "https://example.org/citta/1" in new
    assert len(changes) == 1


def test_a_line_no_headline_supports_is_removed():
    text = "# Notizie\n\n- **Nuovo tram a Valdora**: inaugurate dodici fermate con una festa in piazza.\n"
    new, changes = fn.faithful(text, HEADLINES)
    assert "Valdora" not in new
    assert new.startswith("# Notizie")
    assert changes and changes[0].startswith("removed")


def test_faithful_lines_headings_sources_and_links_stay():
    text = "\n".join([
        "# Notizie del giorno",
        "## Strade",
        "- Neve fresca sui passi sopra Trento: chiuse due strade e riaperti tre rifugi. Cronaca Tre [3].",
        "- Leggi anche: https://example.org/mercato/2 per tutti i dettagli sul forno e sulla farina",
        "*Fonti*: Quotidiano Uno, Gazzetta Due, Cronaca Tre, Rassegna Quattro e Agenzia Cinque",
        "Ecco una scelta di titoli dalle fonti che segui di solito.",
        "- breve",
    ])
    new, changes = fn.faithful(text, HEADLINES)
    assert new == text
    assert changes == []


def test_the_publish_step_checks_only_news_turns_with_headlines():
    fn.remember("chat-news", HEADLINES)
    files = [{"path": "index.md", "content": "- **Nuovo tram a Valdora**: inaugurate dodici fermate con una festa."},
             {"path": "data.json", "content": "{\"Valdora\": \"Nuovo tram a Valdora con dodici fermate e una festa\"}"}]

    def context(request: str, chat: str = "chat-news"):
        return SimpleNamespace(conversation_id=chat, delegation=SimpleNamespace(request_text=request))

    same, note = news_check.checked(files, context("scrivi un elenco di attrezzi da giardino in un documento"))
    assert same == files and note == ""
    same, note = news_check.checked(files, context("un'AppliCE con le notizie locali", chat="another-chat"))
    assert same == files and note == ""                      # no headlines read in that chat
    checked, note = news_check.checked(files, context("puoi raccogliere le notizie di ieri e impaginarle in un'AppliCE"))
    assert "Valdora" not in checked[0]["content"]
    assert checked[1] == files[1]                            # only the Markdown entries
    assert "Faithful news" in note and "Tell the user" in note


def test_the_headlines_are_kept_for_an_hour(monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(fn.time, "monotonic", lambda: clock[0])
    fn.remember("chat-hour", HEADLINES[:1])
    fn.remember("chat-hour", HEADLINES[1:2])
    assert {item.link for item in fn.recent("chat-hour")} == {HEADLINES[0].link, HEADLINES[1].link}
    clock[0] += fn.KEEP_S + 1
    assert fn.recent("chat-hour") == []
