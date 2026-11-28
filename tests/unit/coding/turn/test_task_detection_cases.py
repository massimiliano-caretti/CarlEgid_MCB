"""Coding-mode detection: real programming requests on, everyday uses of "code", "test", "class"... off."""

import pytest

from engine.coding.turn.task_detection import is_coding_request

# Italian and English sample inputs on purpose: they simulate what users type
CODING = [
    "correggi il bug in main.py",
    "scrivi uno script che rinomina le foto",
    "scrivi una funzione python che calcola la mediana",
    "Traceback (most recent call last):\n  File \"a.py\", line 3",
    "refactor the payment module",
    "write a function that parses ISO dates",
    "fix the failing pytest in the repo",
    "add a unit test for the parser",
    "il test della classe Utente fallisce",
    "how do I import a JSON file in Python?",
    "implementa la classe Cliente con i metodi di validazione",
    "my React component re-renders too often",
    "c'è un'eccezione quando apro il file di configurazione yaml con python",
    "```\nprint('hi')\n```",
    "che differenza c'è tra una lista e una tupla in python? fammi un esempio di codice",
    "create a REST endpoint that returns the users",
]
NOT_CODING = [
    "Read the attached text file: what is the secret code word?",
    "qual e' il mio codice fiscale?",
    "qual è il codice segreto scritto nel file?",
    "che tempo fa domani a Modena?",
    "what's the dress code for the wedding?",
    "my zip code is 41121, find restaurants nearby",
    "I have a driving test tomorrow, any tips?",
    "la classe di mia figlia va in gita a Roma",
    "how long does a python snake live?",
    "a cup of java and a croissant, please",
    "riassumi questo documento",
    "translate this sentence into French",
    "dammi la parola in codice del messaggio",
]


@pytest.mark.parametrize("text", CODING)
def test_programming_requests_turn_on_coding_mode(text):
    assert is_coding_request(text) is True


@pytest.mark.parametrize("text", NOT_CODING)
def test_everyday_requests_do_not(text):
    assert is_coding_request(text) is False


def test_open_project_always_coding():
    assert is_coding_request("ciao", project_open=True) is True


@pytest.mark.parametrize("text", ["What does `functools.lru_cache` do in Python?", "perché `parse_date()` restituisce None?",
                                  "what is `std::move` for?"])
def test_inline_code_is_a_strong_clue(text):
    assert is_coding_request(text) is True


def test_inline_plain_words_are_not():
    assert is_coding_request("translate `hello` into Italian") is False


def test_paperwork_to_fill_in_is_not_code():
    """Live 2026-10-24: a message about moving house ("la documentazione da compilare e inviare all'università")
    became a code task with a JSON plan and a list_directory call."""
    from engine.coding.turn.task_detection import is_coding_request

    for text in ("ho la documentazione da compilare e inviare entro mercoledi", "devo compilare il modulo di iscrizione",
                 "compila la domanda per la borsa di studio", "compile a list of hotels in Rome",
                 "ho tre moduli da compilare per il comune"):
        assert not is_coding_request(text), text
    for text in ("compila il progetto con cmake", "perché non compila?", "compilare il modulo python con cython",
                 "compile the code with gcc", "il compilatore dà errore", "compile the report generator script"):
        assert is_coding_request(text), text


def test_filling_in_a_slip_is_not_code():
    """Live 2026-11-14: "mi compili una schedina per il 13" became a coding turn (effort code_change, the analyst
    offered): the verb alone means filling in; compiling software needs the compiler, a build tool, "non compila" or a
    code object."""
    from engine.coding.turn.task_detection import is_coding_request

    for text in ("voglio che usi l'agente specifico per il totocalcio e mi compili una schedina per il 13",
                 "compilami la schedina della settimana", "compila un preventivo per il cliente",
                 "compile the weekly report for the team", "puoi compilare il calendario di dicembre?",
                 "compila la schedina, poi compilala di nuovo con un sistema"):
        assert not is_coding_request(text), text
    for text in ("il codice non compila", "it doesn't compile anymore", "compila il codice sorgente",
                 "compile the project in release mode", "compila con clang", "compilami lo script"):
        assert is_coding_request(text), text
