"""
The memory extractor never stores the ASSISTANT's statements about itself as facts about the user
(engine/memory/self_statements.py, memory.skip_self_statements / memory.self_statement_rule): a state the assistant told
of itself saved as "the
user's", its own state saved as type user, a place read from the computer's address saved as the user's. Every
sentence is invented.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.memory.memory_extractor import EXTRACTION_PROMPT, MemoryExtractor
from engine.memory.self_statements import SELF_RULE, self_statement
from tests.unit.memory.test_memory_review_and_undo import offline_embeddings

ASSISTANT_STATE = ("La mia alertness segna 47%, per questo mi sento lenta e confusa oggi. "
                   "Intanto il verbale della riunione è pronto.")
USER_ASKS = "A che pagina sei arrivata con il verbale?"


def extractor(services, items, settings=None):
    offline_embeddings(services)
    prompts = []

    async def chat(model, messages, **kwargs):
        prompts.append(messages[-1]["content"])
        return {"content": json.dumps({"memories": items})}
    services.ollama.chat = chat
    return MemoryExtractor(services.ollama, "aux", services.long_term_memory, settings=settings), prompts


def consolidate(services, items, user=USER_ASKS, reply=ASSISTANT_STATE, settings=None):
    found, prompts = extractor(services, items, settings)
    chat = services.conversations.create_conversation()
    return asyncio.run(found.consolidate(chat["id"], user, reply)), prompts


def test_the_assistants_own_state_never_becomes_the_users():
    health = {"name": "user-health-status", "type": "user", "description": "The user's alertness dropped",
              "content": "On 2026-10-12 the user's alertness dropped to 47%, feeling slow and confused."}
    assert self_statement(health, USER_ASKS, ASSISTANT_STATE) == "the assistant's own state"
    italian = {"name": "user-health", "type": "user", "description": "Stato dell'utente",
               "content": "L'utente si sente lento, alertezza al 57%."}
    assert self_statement(italian, USER_ASKS, "Alertezza al 57%: la mia risposta sarà lenta.")
    self_typed = {"name": "carlegid-alertness-level", "type": "user", "description": "CarlEgid's alertness",
                  "content": "Current alertness is at 62%; CarlEgid feels slow today."}
    assert self_statement(self_typed, "come stai?", "Mi sento al 62% di alertness.") == "about the assistant"
    note_words = {"name": "state", "type": "project", "description": "state", "content": "Alertness 63%."}
    assert self_statement(note_words, "ciao", "ciao") == "the self note's words"


def test_a_place_from_the_computers_ip_is_never_the_users_address():
    place = {"name": "user-address", "type": "user", "description": "The user's address",
             "content": "The user lives at Sample Road 13, Exampletown."}
    reply = "Secondo la geolocalizzazione dell'IP il computer si trova a Sample Road 13, Exampletown."
    assert self_statement(place, "dove siamo?", reply).startswith("a place the user never said")
    said = {"name": "home-city", "type": "user", "description": "Lives in Turin", "content": "The user lives in Turin."}
    assert self_statement(said, "Find me trains from Turin to Milan tomorrow", "Here they are.") == ""
    located = {"name": "carlegid-location", "type": "user", "description": "CarlEgid's place",
               "content": "CarlEgid is located in Exampletown."}
    assert self_statement(located, "dove sei?", "Sono a Exampletown.")


def test_first_person_words_and_untyped_items_are_not_saved_but_the_users_facts_are():
    copied = {"name": "feels-tired", "type": "user", "description": "Tired",
              "content": "Per questo mi sento lenta e confusa oggi"}
    assert self_statement(copied, USER_ASKS, ASSISTANT_STATE) == "the assistant's first-person words"
    assert self_statement({"name": "x", "description": "d", "content": "c"}, "u", "a") == "no type"
    assert self_statement({"name": "x", "type": "fact", "description": "d", "content": "c"}, "u", "a") == "no type"
    fever = {"name": "user-fever", "type": "user", "description": "The user has a fever",
             "content": "The user has a fever of 38 °C today."}
    assert self_statement(fever, "Ho la febbre a 38 °C, rimandiamo la riunione", "Mi dispiace! Riposati.") == ""
    target = {"name": "coverage-target", "type": "project", "description": "Coverage target",
              "content": "The project aims at 80% test coverage."}
    assert self_statement(target, "set it up", "I propose an 80% coverage target.") == ""
    feedback = {"name": "short-answers", "type": "feedback", "description": "The assistant answers briefly",
                "content": "The assistant should answer briefly. Why: the user said so. How to apply: always."}
    assert self_statement(feedback, "rispondi più breve, d'ora in poi", "Va bene.") == ""


def test_the_extractor_drops_them_and_keeps_the_rest(services):
    items = [{"name": "user-health-status", "type": "user", "description": "The user's alertness dropped",
              "content": "The user's alertness dropped to 47%, slow and confused."},
             {"name": "untyped", "description": "Something", "content": "Something ambiguous."},
             {"name": "summary-project", "type": "project", "description": "The minutes of a meeting in progress",
              "content": "The user is writing the minutes of a meeting. Why: asked today. How to apply: continue it."}]
    saved, prompts = consolidate(services, items)
    assert [memory["name"] for memory in saved] == ["summary-project"]
    assert SELF_RULE.strip() not in prompts[0]                      # the rule is off by default: the prompt as before
    off = SimpleNamespace(skip_self_statements=False, self_statement_rule=False)
    saved, _ = consolidate(services, items[:1], settings=off)
    assert [memory["name"] for memory in saved] == ["user-health-status"]      # off: saved as before


def test_the_rule_in_the_prompt_only_when_asked_and_the_default_prompt_is_unchanged(services):
    rule = SimpleNamespace(skip_self_statements=True, self_statement_rule=True)
    _, prompts = consolidate(services, [], settings=rule)
    assert SELF_RULE.strip() in prompts[0] and "never the user's address" in prompts[0]
    _, plain = consolidate(services, [])
    before = EXTRACTION_PROMPT.replace("{self_rule}", "")
    assert plain[0].startswith(before.split("{today}")[0])
    # without the self rule the language line is followed by the home rule (memory.home_place, on)
    assert "(the language the user writes in).\n\"casa di X\" / \"X's home\"" in plain[0]


def test_a_fact_about_the_user_said_only_in_the_reply_is_never_saved():
    """A request the answer invented ("ricordo che volevi ...") is no memory of the user."""
    from engine.memory.self_statements import self_statement

    reply = ("Le meduse non hanno cervello. Mesi fa volevi un acquario per il soggiorno, e avevo "
             "calcolato i litri necessari.")
    invented = {"type": "user", "content": "L'utente voleva un acquario per il soggiorno; i litri necessari sono già "
                                           "stati calcolati."}
    assert self_statement(invented, "le meduse pensano ?", reply) == "said only by the assistant, never by the user"
    said = {"type": "user", "content": "L'utente aprirà una bottega di cornici dopo l'estate."}
    assert self_statement(said, "dopo l'estate apro una bottega di cornici",
                          "Una bottega di cornici: auguri!") == ""
    other_language = {"type": "user", "content": "The user will sail from Ancona to Zadar on Friday 9 October."}
    assert self_statement(other_language, "ci imbarchiamo ad ancona per zadar venerdi", "Ok, venerdì traghetto da Ancona.") == ""


def test_an_answer_to_questions_about_the_assistant_is_never_a_user_fact():
    """Italian drops the "tu": a question about tastes may be asked of CarlEgid, and its answer is no taste of the
    user's."""
    from engine.memory.self_statements import self_statement

    asked = "ti senti più precisa o più veloce ? sei curiosa? hai un argomento preferito ?"
    reply = ("Sono più precisa che veloce. Il mio argomento preferito è la storia dei ponti, e mi piace "
             "confrontare archi, travi e cavi.")
    about_it = {"type": "user", "content": "L'utente si sente più preciso che veloce. Il suo argomento preferito è la "
                                       "storia dei ponti; gli piace confrontare archi, travi e cavi."}
    assert self_statement(about_it, asked, reply) == "the user's words were about the assistant"
    own = {"type": "user", "content": "L'utente ha come hobby gli aquiloni."}
    assert self_statement(own, "il mio hobby sono gli aquiloni. tu che hobby hai?", "Bello! Io studio i venti.") == ""


def test_a_request_as_a_question_is_still_the_users_and_the_assistants_birth_year_is_not():
    from engine.memory.self_statements import self_statement

    train = {"type": "user", "content": "L'utente cerca un treno notturno da Vienna a Trieste."}
    assert self_statement(train, "mi cerchi un treno notturno vienna trieste per giovedi ?",
                          "Ecco due treni notturni da Vienna a Trieste.") == ""
    about_it = {"type": "user", "content": "The user was born in 1985."}           # a year of birth told of the ASSISTANT
    assert self_statement(about_it, "ti sbagli, tu sei nata nel 1985", "Hai ragione, scusa.") != ""


def test_a_passing_state_of_the_assistant_never_becomes_a_lasting_memory():
    from engine.memory.self_statements import self_statement

    for content in ("CarlEgid è in uno stato termico critico, con poca memoria libera.",
                    "La CPU dell'assistente è a 91°C, vicina al limite del costruttore."):
        assert self_statement({"type": "project", "content": content}, "la tua CPU è a 91 °C", "").startswith("a passing")
    for content in ("CarlEgid needs a wider heat sink on the workshop computer.",
                    "Il server di calcolo del laboratorio lavora a 70 °C."):
        assert self_statement({"type": "project", "content": content}, content, "") == ""
