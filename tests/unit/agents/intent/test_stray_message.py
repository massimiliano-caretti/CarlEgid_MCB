"""
The stray-message assessment (engine/agents/intent/stray_message.py), its context (stray_context.py) and its notes
(stray_notes.py), without a model:

  - a precision table of positives and negatives (Italian and English, plus French, Spanish, German, Portuguese,
    Russian, Chinese, Japanese): every negative stays None (false-positive rate 0), every positive gets its kind;
  - the real case: "CARLEGID_CODING" while a task is in progress is a TOKEN with the folder of that name as a reading;
  - the names of a fake project (folders, files, the chat title, a project, a "/" command, a card option, a memory);
  - the three notes (ask / no-ask, ignore, explained) and the answer "ignore it" in 9 languages.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from engine.agents.intent import stray_context as C
from engine.agents.intent import stray_message as S
from engine.agents.intent import stray_notes as N
from engine.agents.intent.stray_turn import is_ignore_answer

TRACEBACK = ("Traceback (most recent call last):\n  File \"parser.py\", line 12, in parse\n    return items[0]\n"
             "IndexError: list index out of range")
LOG = ("2026-11-07 06:01:02 INFO engine started\n2026-11-07 06:01:03 WARNING slow disk\n"
       "2026-11-07 06:01:09 ERROR worker 3 died")
CODE = "```python\ndef parse(text):\n    items = text.split()\n    return items[0]\n```"
CODE_BARE = "def parse(text):\n    items = text.split()\n    return items[0]"

SITUATIONS = {
    # work in progress, an Italian coding chat
    "W": S.Situation(work='the todo list has 2 open items, now "Run the test battery"', earlier=True, coding=True,
                     chat_languages=["it"] * 4, interface_language="it",
                     recent_text="Sto correggendo il parser; la batteria di test gira in background."),
    # work in progress, an English coding chat
    "E": S.Situation(work='background task(s) running: "pytest tests/unit"', earlier=True, coding=True,
                     chat_languages=["en"] * 4, interface_language="en",
                     recent_text="I am fixing the parser while the test battery runs in the background."),
    # an Italian chat, nothing in progress
    "I": S.Situation(earlier=True, chat_languages=["it"] * 4, interface_language="it",
                     recent_text="Ciao! Oggi parliamo della cena di stasera e del menù."),
    # the first message of a chat
    "F": S.Situation(interface_language="it"),
    # the previous answer ended with a question / an ask_user card
    "P": S.Situation(work="the todo list has 1 open item", earlier=True, pending_question=True, coding=True,
                     chat_languages=["it"] * 4, interface_language="it"),
}
NAMES = {"carlegid coding": S.Match("folder", "CARLEGID_CODING", "/home/me/PYTHON CODE/CARLEGID_CODING"),
         "relazione annuale": S.Match("project", "Relazione annuale"),
         "refactoring del parser": S.Match("title", "Refactoring del parser")}
COMMANDS = frozenset({"rename", "compact", "help", "model", "effort", "settings", "investigate"})


def _find(text: str) -> list[S.Match]:
    match = NAMES.get(S.name_key(text))
    return [match] if match else []


POSITIVES = [
    # the real case and other bare tokens (an identifier, a path, a file, a link)
    ("W", "CARLEGID_CODING", S.TOKEN), ("I", "CARLEGID_CODING", S.TOKEN), ("W", "PARSER_V2", S.TOKEN),
    ("W", "src/engine/main.py", S.TOKEN), ("W", "~/Documents/report.pdf", S.TOKEN), ("W", "notes.txt", S.TOKEN),
    ("W", "https://example.com/docs", S.TOKEN), ("E", "parse_items", S.TOKEN), ("E", "fetchUserData", S.TOKEN),
    ("E", "/home/me/PYTHON CODE/CARLEGID_CODING", S.TOKEN), ("E", "`config.yaml`", S.TOKEN),
    # a copy of a name of the context
    ("I", "relazione annuale", S.NAME), ("I", "Refactoring del parser", S.NAME), ("I", "carlegid coding", S.NAME),
    # a chat command without its slash, misspelt or unknown
    ("I", "rename CARLEGID_CODING", S.COMMAND), ("W", "compact", S.COMMAND), ("W", "model qwen3:8b", S.COMMAND),
    ("E", "effort deep", S.COMMAND), ("F", "renmae", S.COMMAND), ("W", "comapct", S.COMMAND),
    ("W", "/renmae CARLEGID_CODING", S.COMMAND), ("E", "/compatc", S.COMMAND), ("E", "/frobnicate now", S.COMMAND),
    ("W", "settings", S.COMMAND),
    # a pasted block with no request while work is in progress
    ("W", TRACEBACK, S.PASTED), ("E", LOG, S.PASTED), ("W", CODE, S.PASTED), ("E", CODE_BARE, S.PASTED),
    # cut off mid-sentence
    ("W", "correggi il test e", S.CUT_OFF), ("E", "fix the tests and", S.CUT_OFF),
    ("W", "aggiungi una funzione per", S.CUT_OFF), ("E", "change the config to use (", S.CUT_OFF),
    ("W", "ecco l'errore:", S.CUT_OFF), ("E", 'the error says "cannot open', S.CUT_OFF),
    ("W", "sposta il file nella cartella,", S.CUT_OFF), ("E", "corrige le test et", S.CUT_OFF),
    ("E", "arregla el test y", S.CUT_OFF), ("E", "behebe den Test und", S.CUT_OFF),
    ("E", "corrija o teste e", S.CUT_OFF),
    # a reversal that does not say what to do instead
    ("W", "no aspetta", S.REVERSAL), ("W", "l'altro", S.REVERSAL), ("E", "no wait", S.REVERSAL),
    ("E", "the other one", S.REVERSAL), ("E", "not that", S.REVERSAL), ("E", "espera", S.REVERSAL),
    ("E", "warte", S.REVERSAL),
    # a reference with nothing before it
    ("F", "fai lo stesso", S.DANGLING), ("F", "do the same", S.DANGLING), ("F", "come abbiamo detto", S.DANGLING),
    ("F", "like before", S.DANGLING),
    # a language the chat never used, off its topic
    ("I", "Ich bin heute Abend nicht zu Hause, das ist sicher", S.LANGUAGE),
    ("I", "the meeting is moved to five and we are not late", S.LANGUAGE),
    ("I", "je suis en retard pour le dîner ce soir", S.LANGUAGE),
]

NEGATIVES = [
    # acknowledgements, greetings, "continue", numbers and letters
    ("W", "ok"), ("W", "grazie"), ("W", "vai avanti"), ("W", "2"), ("W", "sì"), ("W", "NON CONSIDERARLO VAI AVANTI"),
    ("W", "continua"), ("W", "procedi"), ("W", "ok grazie"), ("W", "perfetto, continua"), ("W", "va bene"),
    ("W", "ciao"), ("W", "buongiorno"), ("F", "ciao come stai"), ("E", "thanks!"), ("E", "great job"),
    ("E", "yes please"), ("W", "sì, vai"), ("W", "👍"), ("W", "1, 3"), ("W", "b"), ("E", "gracias"),
    ("E", "merci beaucoup"), ("E", "danke schön"), ("E", "obrigado"), ("E", "спасибо"), ("E", "谢谢"),
    ("E", "ありがとう"),
    # answers to a pending question / card
    ("P", "Salvare la todo list in quella cartella"), ("P", "CARLEGID_CODING"), ("P", "no aspetta"), ("P", "2"),
    # clear short requests and questions
    ("W", "fix the tests"), ("W", "run tests"), ("W", "esegui i test"), ("W", "lancia la batteria di test"),
    ("W", "correggi il bug nel parser"), ("E", "add a docstring to parse_items"), ("W", "perché fallisce?"),
    ("E", "what is it for"), ("W", "stop"), ("W", "help"), ("W", "aggiorna il changelog per favore"),
    ("W", "fai anche il changelog"), ("W", "e il changelog?"), ("E", "rename parse_items to parse_all"),
    ("W", "rename CARLEGID_CODING"), ("E", "Please write the tests for parse_items in tests/test_parse.py"),
    ("W", "Fix this:\n```py\nx = 1\n```"), ("E", TRACEBACK + "\nwhy does this fail?"),
    # statements on the chat's topic, sentences that end normally
    ("W", "non funziona ancora"), ("W", "il test fallisce ancora"), ("E", "makes sense"), ("E", "ok then"),
    ("E", "I'd love to"), ("E", "log in"), ("I", "I think so"), ("E", "pytest -x tests/unit"), ("E", "git status"),
    ("E", "hmm..."), ("W", "va bene :("), ("E", "crash"),
    # nothing in progress: a file, a link, a pasted error are cheap to act on
    ("F", "main.py"), ("F", "https://example.com/article"), ("I", TRACEBACK), ("I", "parse_items"),
    # a known "/" command is handled by the interface or the engine
    ("W", "/investigate the parser"),
    # more everyday replies in the middle of a task
    ("W", "decidi tu"), ("W", "come preferisci"), ("W", "lascia stare"), ("W", "aspetta che controllo"),
    ("W", "ho riavviato il server"), ("W", "ora funziona"), ("W", "tutto verde"), ("W", "eccomi"), ("W", "il primo"),
    ("W", "opzione 2"), ("W", "e quindi"), ("W", "non toccare il config"), ("W", "solo i test unitari"),
    ("W", "sto uscendo, continua tu"), ("E", "lgtm"), ("E", "never mind"), ("E", "still failing"),
    ("E", "same error"), ("E", "the first one"), ("E", "your call"), ("E", "next step"), ("E", "resume"),
    ("E", "clear"), ("E", "chat"), ("E", "without touching the config"), ("E", "take your time"),
    ("E", "d'accord, continue"), ("E", "vale, sigue"), ("E", "weiter so"), ("E", "tudo bem"),
]


def _assess(situation: str, text: str):
    return S.assess(text, SITUATIONS[situation], _find, known_commands=COMMANDS)


def test_the_precision_table():
    """At least 40 positives and 40 negatives: no false positive, every positive with its kind."""
    assert len(POSITIVES) >= 40 and len(NEGATIVES) >= 40
    false_positives = [(s, t, a.kind) for s, t in NEGATIVES if (a := _assess(s, t)) is not None]
    missed = [(s, t, kind, getattr(_assess(s, t), "kind", None)) for s, t, kind in POSITIVES
              if getattr(_assess(s, t), "kind", None) != kind]
    assert false_positives == [] and missed == []


def test_the_real_case_is_a_token_with_the_folder_as_a_reading():
    ambiguity = _assess("W", "CARLEGID_CODING")
    assert ambiguity.kind == S.TOKEN and ambiguity.matches[0].kind == "folder"
    note = N.ask_note(ambiguity, SITUATIONS["W"])
    assert note.startswith("## Message that may be a mistake\nThe user's message is only: \"CARLEGID_CODING\" while "
                           'the todo list has 2 open items, now "Run the test battery".')
    lines = note.split("Plausible meanings:\n")[1].splitlines()
    assert lines[0].startswith("- Use the folder /home/me/PYTHON CODE/CARLEGID_CODING for the current work")
    assert lines[-1] == "- Ignore it and continue the current work" and len(lines) <= N.MAX_READINGS + 1
    assert "A new name for this chat (the /rename command)" in note


@pytest.mark.parametrize("text", ["ignora", "NON CONSIDERARLO VAI AVANTI", "never mind, go on", "oublie ça",
                                  "olvídalo", "vergiss es", "esquece", "игнорируй", "忽略", "無視して"])
def test_ignore_answers_in_the_interface_languages(text):
    assert is_ignore_answer(text, [])


def test_an_option_picked_is_ignore_only_when_it_is_the_ignore_option():
    options = ["Use it as a test project and continue", "Ignore it and continue the current work"]
    assert is_ignore_answer("Ignore it and continue the current work", options)
    assert not is_ignore_answer("Use it as a test project and continue", options)
    assert not is_ignore_answer("Usa la cartella per la todo list", options)


# --------------------------------------------------------------------------- #
# Names of a fake project
# --------------------------------------------------------------------------- #

def test_names_of_a_fake_project(tmp_path):
    project = tmp_path / "PYTHON CODE" / "CarlEgid_MCB"
    (project / "docs").mkdir(parents=True)
    (project / "release_notes.md").write_text("x")
    (tmp_path / "PYTHON CODE" / "CARLEGID_CODING").mkdir()
    added = tmp_path / "data"
    (added / "Relazione").mkdir(parents=True)
    folders = C.folders_to_look_in(project, [added])
    memory = SimpleNamespace(list_all=lambda user: [{"name": "CarlEgid coding", "description": "How we code"}])
    services = SimpleNamespace(projects=SimpleNamespace(list=lambda user: [{"name": "carlegid-coding"}]),
                               long_term_memory=memory)
    earlier = [{"role": "user", "content": "start"},
               {"role": "assistant", "content": "", "attachments": [
                   {"kind": "choices", "options": ["CarlEgid CODING"],
                    "questions": [{"question": "Which?", "options": [{"label": "CarlEgid CODING"}]}]}]}]
    found = C.context_names(services, "CARLEGID_CODING", conversation={"title": "CarlEgid Coding"}, earlier=earlier,
                            user_id=None, folders=folders, commands=COMMANDS)
    kinds = [m.kind for m in found]
    assert kinds[0] == "folder" and found[0].detail.endswith("CARLEGID_CODING")
    assert {"title", "project", "option", "memory"} <= set(kinds)
    assert [m.kind for m in C.existing_names("release_notes", folders)] == ["file"]
    assert [m.kind for m in C.existing_names("relazione", folders)] == ["folder"]
    assert C.context_names(services, "rename", conversation={"title": "x"}, earlier=[], user_id=None,
                           folders=folders, commands=COMMANDS)[-1].label == "/rename"


def test_a_chat_titled_after_its_first_message_is_no_name_match():
    found = C.context_names(SimpleNamespace(), "Parser bug", conversation={"title": "Parser bug"},
                            earlier=[{"role": "user", "content": "Parser bug"}], user_id=None, folders=[],
                            commands=COMMANDS)
    assert found == []


def test_the_answer_waits_for_a_question_or_a_card():
    assert C.waits_for_answer([{"role": "assistant", "content": "Quale preferisci?**"}])
    assert C.waits_for_answer([{"role": "assistant", "content": "", "attachments": [{"kind": "choices",
                                                                                     "options": ["a", "b"]}]}])
    assert not C.waits_for_answer([{"role": "assistant", "content": "Fatto."}])


# --------------------------------------------------------------------------- #
# The notes
# --------------------------------------------------------------------------- #

def test_the_notes():
    situation = SITUATIONS["W"]
    no_ask = N.ask_note(_assess("W", "fix the tests and"), situation, may_ask=False)
    assert "it looks cut off: it ends with and" in no_ask and "do not ask another" in no_ask
    assert "Ignore it and continue" not in no_ask
    pasted = N.ask_note(_assess("W", TRACEBACK), situation)
    assert "a pasted error with no request" in pasted and "- Fix this error" in pasted and " ⏎ " in pasted
    command = N.ask_note(_assess("I", "rename CARLEGID_CODING"), SITUATIONS["I"])
    assert 'Rename this chat to "CARLEGID_CODING"' in command and "- Ignore it (sent by mistake)" in command
    language = N.ask_note(_assess("I", "je suis en retard pour le dîner ce soir"), SITUATIONS["I"])
    assert "(in French, while the chat is in Italian)" in language
    assert N.ignore_note("CARLEGID_CODING", situation.work) == (
        '## Message to ignore\nThe user said to ignore the message "CARLEGID_CODING": say so in one short line and '
        'continue the work in progress exactly where it stopped (the todo list has 2 open items, now "Run the test '
        'battery"), without re-discussing it.')
    assert N.explained_note("CARLEGID_CODING", 'the chat was renamed to "CARLEGID_CODING"') == (
        '## Earlier message explained\nThe earlier message "CARLEGID_CODING" is explained: the chat was renamed to '
        '"CARLEGID_CODING". Say it in one short line if useful, then continue.')

