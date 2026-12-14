"""
Faithful news (engine/assistant/faithful_news.py, engine/tools/artifacts/news_check.py): an AppliCE made from the news
says only what the headlines say. Live 2026-12-14: "the government is stuck" for a headline about the opposition,
a "quarrel" and an "accusation" added to a match report. Test headlines are made up and neutral.
"""

from __future__ import annotations

from types import SimpleNamespace

from engine.assistant import faithful_news as fn
from engine.tools.artifacts import news_check

HEADLINES = [
    fn.Headline("Coalizione in stallo sul programma: su cosa non sono d&#8217;accordo i due partiti di opposizione",
                "Quotidiano Uno", "2026-12-14 07:46", "https://example.org/politica/1"),
    fn.Headline("Zero tiri in porta, la palla del gol regalata, la rissa nel finale: Aurora, il difensore è un problema",
                "Gazzetta Due", "2026-12-14 07:40", "https://example.org/calcio/2"),
    fn.Headline("Schianto frontale tra auto e camper sulla statale vicino a Borea: tre feriti gravi",
                "Cronaca Tre", "2026-12-14 07:30", "https://example.org/cronaca/3"),
]


def test_a_line_that_embellishes_a_headline_becomes_the_headline():
    text = ("- **Aurora, rissa in finale**: zero tiri in porta per la squadra del gol regalato; la contesa culmina con "
            "una lite e l'accusa contro il difensore. Gazzetta Due [2].")
    new, changes = fn.faithful(text, HEADLINES)
    assert new == "- " + HEADLINES[1].line()
    assert "lite" in changes[0] and "replaced" in changes[0]


def test_a_distorted_line_is_set_back_to_its_headline():
    text = "- **Le opposizioni non si trovano d'accordo sul programma**: il Governo di Roma è bloccato su tutto. [1]"
    new, changes = fn.faithful(text, HEADLINES)
    assert new.startswith("- **Coalizione in stallo sul programma: su cosa non sono d’accordo")   # entity decoded
    assert "https://example.org/politica/1" in new
    assert len(changes) == 1


def test_a_line_no_headline_supports_is_removed():
    text = "# Notizie\n\n- **Incendio a Valdora**: evacuate duecento famiglie dopo un'esplosione in centro.\n"
    new, changes = fn.faithful(text, HEADLINES)
    assert "Valdora" not in new
    assert new.startswith("# Notizie")
    assert changes and changes[0].startswith("removed")


def test_faithful_lines_headings_sources_and_links_stay():
    text = "\n".join([
        "# Notizie del giorno",
        "## Cronaca",
        "- Schianto frontale tra auto e camper sulla statale vicino a Borea: tre feriti gravi. Cronaca Tre [3].",
        "- Leggi anche: https://example.org/calcio/2 per tutti i dettagli della partita di ieri sera",
        "*Fonti*: Quotidiano Uno, Gazzetta Due, Cronaca Tre, Rassegna Quattro e Agenzia Cinque",
        "Ecco le notizie principali di questa mattina raccolte dalle tue fonti.",
        "- breve",
    ])
    new, changes = fn.faithful(text, HEADLINES)
    assert new == text
    assert changes == []


def test_the_publish_step_checks_only_news_turns_with_headlines():
    fn.remember("chat-news", HEADLINES)
    files = [{"path": "index.md", "content": "- **Incendio a Valdora**: evacuate duecento famiglie in centro città."},
             {"path": "data.json", "content": "{\"Valdora\": \"Incendio a Valdora in centro città stamattina\"}"}]

    def context(request: str, chat: str = "chat-news"):
        return SimpleNamespace(conversation_id=chat, delegation=SimpleNamespace(request_text=request))

    same, note = news_check.checked(files, context("scrivimi una poesia sull'inverno in un documento"))
    assert same == files and note == ""
    same, note = news_check.checked(files, context("le notizie di oggi in un'AppliCE", chat="another-chat"))
    assert same == files and note == ""                      # no headlines read in that chat
    checked, note = news_check.checked(files, context("mi dai le notizie di oggi e me le impagini dentro un'AppliCE"))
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
