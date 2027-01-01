"""
DESK-09's grammar (engine/tools/desktop/instant_grammar.py), blocking acceptance: a table of Italian and English
utterances with the one command each names, or None (the turn goes to the model). It covers scrolling, repeats
("ancora un po'" = half the last scroll within 15 s), tabs, zoom, key combinations, the click at the pointer, opening
an app / folder / site, the find bar, back / forward / reload (only in a known browser), and what must NEVER be a
command: compositions, questions, quoted mentions, negations, two commands at once, ambiguous words.
"""

from __future__ import annotations

import time

import pytest

from engine.tools.desktop import instant_grammar as grammar
from engine.tools.desktop.instant_grammar import Command, Moment

BROWSER = Moment(app="firefox Example Domain - Mozilla Firefox", now=1000.0)
EDITOR = Moment(app="gedit notes.txt", now=1000.0)
LAST_DOWN = Command("scroll", "it", direction="down", clicks=5)
RECENT = Moment(app="firefox", last=LAST_DOWN, last_at=995.0, now=1000.0)      # 5 s ago
OLD = Moment(app="firefox", last=LAST_DOWN, last_at=980.0, now=1000.0)         # 20 s ago: too old
AFTER_ZOOM = Moment(app="gedit", last=Command("key", "it", keys="ctrl+plus", verb="zoom_in"), last_at=998.0,
                    now=1000.0)
AFTER_TYPING = Moment(app="gedit", last=Command("type", "it", text="ciao"), last_at=999.0, now=1000.0)

# (utterance, moment, expected command (Command.describe) or None, its language)
TABLE = [
    # scrolling, Italian
    ("scorri in basso", BROWSER, "scroll down 5", "it"),
    ("Scorri in basso.", BROWSER, "scroll down 5", "it"),
    ("scorri giù", EDITOR, "scroll down 5", "it"),
    ("scorri la pagina in basso", BROWSER, "scroll down 5", "it"),
    ("scorri in alto", BROWSER, "scroll up 5", "it"),
    ("scorri in basso un po'", BROWSER, "scroll down 2", "it"),
    ("scorri un po’ in alto", BROWSER, "scroll up 2", "it"),
    ("scorri in basso di 3", BROWSER, "scroll down 3", "it"),
    ("scorri molto in basso", BROWSER, "scroll down 15", "it"),
    ("scorri a destra", BROWSER, "scroll right 5", "it"),
    ("scorri verso sinistra", BROWSER, "scroll left 5", "it"),
    ("scendi", BROWSER, "scroll down 5", "it"),
    ("sali di poco", BROWSER, "scroll up 2", "it"),
    ("più giù", BROWSER, "scroll down 5", "it"),
    ("per favore scorri in basso", BROWSER, "scroll down 5", "it"),
    ("CarlEgid, scorri in basso per favore", BROWSER, "scroll down 5", "it"),
    ("puoi scorrere in basso?", BROWSER, "scroll down 5", "it"),
    # scrolling, English
    ("scroll down", BROWSER, "scroll down 5", "en"),
    ("Scroll up a bit", BROWSER, "scroll up 2", "en"),
    ("scroll down the page", BROWSER, "scroll down 5", "en"),
    ("scroll right 3 times", BROWSER, "scroll right 3", "en"),
    ("scroll down a lot", BROWSER, "scroll down 15", "en"),
    ("can you scroll down please?", BROWSER, "scroll down 5", "en"),
    # repeats: again = the same scroll, "a bit more" = half of it, only within 15 s
    ("ancora", RECENT, "scroll down 5", "it"),
    ("ancora un po'", RECENT, "scroll down 3", "it"),
    ("scorri ancora", RECENT, "scroll down 5", "it"),
    ("scorri ancora un po'", RECENT, "scroll down 3", "it"),
    ("di nuovo", RECENT, "scroll down 5", "it"),
    ("ancora giù", RECENT, "scroll down 5", "it"),
    ("again", RECENT, "scroll down 5", "en"),
    ("a bit more", RECENT, "scroll down 3", "en"),
    ("scroll down again", RECENT, "scroll down 5", "en"),
    ("ancora", AFTER_ZOOM, "key ctrl+plus", "it"),
    ("ancora un po'", OLD, None, ""),                                   # the last scroll is 20 s old
    ("ancora", BROWSER, None, ""),                                      # nothing to repeat
    ("ancora", AFTER_TYPING, None, ""),                                 # typing is never repeated by itself
    ("ancora un po'", AFTER_ZOOM, None, ""),                            # "a bit more" is only for a scroll
    # dictation: only the text is typed, whatever it says
    ("scrivi la frase scorri in basso", BROWSER, "type scorri in basso", "it"),
    ("scrivi: non scorrere", BROWSER, "type non scorrere", "it"),
    ("scrivi 'Ciao a tutti'", BROWSER, "type Ciao a tutti", "it"),
    ("scrivi “premi invio”", BROWSER, "type premi invio", "it"),
    ("scrivi il testo: Buongiorno, Mario!", BROWSER, "type Buongiorno, Mario!", "it"),
    ("digita 1234", EDITOR, "type 1234", "it"),
    ("type Hello World", EDITOR, "type Hello World", "en"),
    ("type the text scroll down", EDITOR, "type scroll down", "en"),
    ("write: see you tomorrow", EDITOR, "type see you tomorrow", "en"),
    ("scrivi ciao", EDITOR, None, ""),                                  # no marker: "scrivi ..." may ask to compose
    ("scrivi una mail a Mario per dirgli che arrivo", EDITOR, None, ""),
    ("scrivi il testo della lettera", EDITOR, None, ""),                # "il testo della ...": compose it
    ("write a poem about the sea", EDITOR, None, ""),
    ("scrivi \"ciao\" e premi invio", EDITOR, None, ""),                # two commands
    # quoted words outside a dictation are mentioned, not ordered
    ("il comando \"scorri in basso\" cosa fa", BROWSER, None, ""),
    ("\"scorri in basso\"", BROWSER, None, ""),
    ("what does 'scroll down' do", BROWSER, None, ""),
    # negations do nothing
    ("non scorrere", BROWSER, None, ""),
    ("non scorrere in basso", BROWSER, None, ""),
    ("per favore non premere invio", BROWSER, None, ""),
    ("don't scroll down", BROWSER, None, ""),
    ("do not close the tab", BROWSER, None, ""),
    ("never press enter", BROWSER, None, ""),
    # questions, two commands, leftovers
    ("scorri in basso?", BROWSER, None, ""),
    ("come faccio a scorrere in basso?", BROWSER, None, ""),
    ("scorri in basso e poi clicca su Salva", BROWSER, None, ""),
    ("scorri", BROWSER, None, ""),
    ("giù", BROWSER, None, ""),
    # keys
    ("premi invio", EDITOR, "key Return", "it"),
    ("premi il tasto esc", EDITOR, "key Escape", "it"),
    ("premi ctrl+c", EDITOR, "key ctrl+c", "it"),
    ("premi control shift t", BROWSER, "key ctrl+shift+t", "it"),
    ("premi ctrl e c", EDITOR, "key ctrl+c", "it"),
    ("premi alt f4", EDITOR, "key alt+F4", "it"),
    ("premi freccia giù", EDITOR, "key Down", "it"),
    ("premi pagina giù", EDITOR, "key Page_Down", "it"),
    ("press enter", EDITOR, "key Return", "en"),
    ("press ctrl+alt+delete", EDITOR, "key ctrl+alt+Delete", "en"),
    ("hit shift+delete", EDITOR, "key shift+Delete", "en"),
    ("press page down", EDITOR, "key Page_Down", "en"),
    ("premi Salva", EDITOR, None, ""),                                  # a button, not a key: the model finds it
    ("premi shift", EDITOR, None, ""),
    ("press ctrl+c+v", EDITOR, None, ""),                               # two keys: not one combination
    # tabs, find, back / forward / reload: only in a known browser
    ("nuova scheda", BROWSER, "key ctrl+t", "it"),
    ("apri una nuova scheda", BROWSER, "key ctrl+t", "it"),
    ("new tab", BROWSER, "key ctrl+t", "en"),
    ("chiudi la scheda", BROWSER, "key ctrl+w", "it"),
    ("close this tab", BROWSER, "key ctrl+w", "en"),
    ("scheda successiva", BROWSER, "key ctrl+Tab", "it"),
    ("next tab", BROWSER, "key ctrl+Tab", "en"),
    ("scheda precedente", BROWSER, "key ctrl+shift+Tab", "it"),
    ("vai alla scheda 3", BROWSER, "key ctrl+3", "it"),
    ("go to tab two", BROWSER, "key ctrl+2", "en"),
    ("riapri la scheda chiusa", BROWSER, "key ctrl+shift+t", "it"),
    ("cerca nella pagina", BROWSER, "key ctrl+f", "it"),
    ("find in page", BROWSER, "key ctrl+f", "en"),
    ("torna indietro", BROWSER, "key alt+Left", "it"),
    ("go back", BROWSER, "key alt+Left", "en"),
    ("torna avanti", BROWSER, "key alt+Right", "it"),
    ("go forward", BROWSER, "key alt+Right", "en"),
    ("ricarica la pagina", BROWSER, "key F5", "it"),
    ("refresh", BROWSER, "key F5", "en"),
    ("nuova scheda", EDITOR, None, ""),                                 # not a browser: the model's
    ("torna indietro", EDITOR, None, ""),
    ("reload the page", EDITOR, None, ""),
    ("find in page", EDITOR, None, ""),
    ("avanti", BROWSER, None, ""),                                      # also "go on": never guessed
    ("vai avanti", BROWSER, None, ""),
    ("aggiorna", BROWSER, None, ""),                                    # also "update"
    # zoom: in any program
    ("zoom avanti", EDITOR, "key ctrl+plus", "it"),
    ("zoom in", EDITOR, "key ctrl+plus", "en"),
    ("rimpicciolisci", EDITOR, "key ctrl+minus", "it"),
    ("zoom out", EDITOR, "key ctrl+minus", "en"),
    ("ripristina lo zoom", EDITOR, "key ctrl+0", "it"),
    ("reset zoom", EDITOR, "key ctrl+0", "en"),
    ("ingrandisci", EDITOR, None, ""),                                  # also "maximise"
    # the click at the pointer
    ("clicca", EDITOR, "click left 1", "it"),
    ("clicca qui", EDITOR, "click left 1", "it"),
    ("fai doppio clic", EDITOR, "click left 2", "it"),
    ("clic destro", EDITOR, "click right 1", "it"),
    ("click here", EDITOR, "click left 1", "en"),
    ("double-click", EDITOR, "click left 2", "en"),
    ("right click", EDITOR, "click right 1", "en"),
    ("middle click", EDITOR, "click middle 1", "en"),
    ("clicca su Salva", EDITOR, None, ""),                              # finding "Salva" is the model's work
    # opening (the runtime opens only when exactly one app / folder / site exists)
    ("apri firefox", EDITOR, "open any firefox", "it"),
    ("apri la calcolatrice", EDITOR, "open any calcolatrice", "it"),
    ("avvia il terminale", EDITOR, "open app terminale", "it"),
    ("apri l'app Impostazioni", EDITOR, "open app Impostazioni", "it"),
    ("apri la cartella Documenti", EDITOR, "open folder Documenti", "it"),
    ("vai su github.com", EDITOR, "open site github.com", "it"),
    ("apri il sito example.org/docs", EDITOR, "open site example.org/docs", "it"),
    ("launch gedit", EDITOR, "open app gedit", "en"),
    ("open the downloads folder", EDITOR, "open folder downloads", "en"),
    ("open https://example.com", EDITOR, "open site https://example.com", "en"),
    ("go to wikipedia.org", EDITOR, "open site wikipedia.org", "en"),
    ("vai su youtube", EDITOR, None, ""),                               # an address is needed
    ("apri il file note.txt", EDITOR, None, ""),                        # files: the model's open_path
    ("apri una nuova finestra", EDITOR, None, ""),
    ("go to sleep", EDITOR, None, ""),
]


@pytest.mark.parametrize("utterance, moment, expected, lang", TABLE, ids=[row[0] for row in TABLE])
def test_each_utterance_names_its_command_or_none(utterance, moment, expected, lang):
    command = grammar.interpret(utterance, moment)
    assert (command.describe() if command else None) == expected
    if command is not None:
        assert command.lang == lang


def test_the_table_is_large_and_covers_every_kind():
    assert len(TABLE) >= 80
    kinds = {row[2].split()[0] for row in TABLE if row[2]}
    assert kinds == {"scroll", "key", "type", "click", "open"}
    assert sum(1 for row in TABLE if row[2] is None) >= 30          # what must stay the model's is tested as much
    assert {row[3] for row in TABLE if row[2]} == {"it", "en"}


def test_half_of_the_last_scroll_chains_and_never_goes_below_one_step():
    moment = RECENT
    clicks = []
    for _ in range(4):
        command = grammar.interpret("ancora un po'", moment)
        clicks.append(command.clicks)
        moment = Moment(app="firefox", last=command, last_at=moment.now, now=moment.now + 2)
    assert clicks == [3, 2, 1, 1]


def test_the_parse_is_pure_and_fast():
    started = time.perf_counter()
    for _ in range(200):
        for utterance, *_rest in TABLE:
            grammar.parse(utterance)
    each_ms = (time.perf_counter() - started) * 1000 / (200 * len(TABLE))
    assert each_ms < 2.0, each_ms                   # measured ~0.03 ms; far below the turn's own costs
    assert grammar.parse(None) is None and grammar.parse("") is None


def test_browsers_are_told_by_their_program_name():
    for app in ("firefox Mozilla Firefox", "Navigator", "Google-chrome", "chromium-browser", "Brave-browser",
                "org.gnome.Epiphany", "Microsoft-edge", "vivaldi-stable", "LibreWolf"):
        assert grammar.is_browser(app), app
    for app in ("gedit", "org.gnome.Nautilus Files", "libreoffice-writer", "", "Thunderbird"):
        assert not grammar.is_browser(app), app
