"""
The memory extractor never stores the ASSISTANT's statements about itself as facts about the user
(engine/memory/self_statements.py, memory.skip_self_statements / memory.self_statement_rule; the fix of 2026-10-15).

The shapes are those of the real cases (paraphrased, no personal data): the assistant's own alertness and fear for
its body saved as "the user's", the self's own state saved as type user, an IP-based place saved as an address.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from engine.memory.memory_extractor import EXTRACTION_PROMPT, MemoryExtractor
from engine.memory.self_statements import SELF_RULE, self_statement
from tests.unit.memory.test_memory_review_and_undo import offline_embeddings

ASSISTANT_STATE = ("La mia alertness è scesa al 47%, quindi mi sento un po' più stanca e spaventata per il mio corpo. "
                   "Comunque eccoti il riassunto che volevi.")
USER_ASKS = "Dimmi come procede il riassunto del documento"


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
              "content": "On 2026-10-12 the user's alertness dropped to 47%, feeling tired and afraid about their body."}
    assert self_statement(health, USER_ASKS, ASSISTANT_STATE) == "the assistant's own state"
    italian = {"name": "user-health", "type": "user", "description": "Stato dell'utente",
               "content": "L'utente avverte paura legata al corpo, alertezza al 57%."}
    assert self_statement(italian, USER_ASKS, "La mia alertezza è al 57%, ho paura per il mio corpo.")
    self_typed = {"name": "carlegid-alertness-level", "type": "user", "description": "CarlEgid's alertness",
                  "content": "Current alertness is at 62%; CarlEgid feels scared regarding her body."}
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
              "content": "Mi sento un po' più stanca e spaventata oggi"}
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
              "content": "The user's alertness dropped to 47%, afraid about their body."},
             {"name": "untyped", "description": "Something", "content": "Something ambiguous."},
             {"name": "summary-project", "type": "project", "description": "A document summary in progress",
              "content": "The user is summarising a document. Why: asked today. How to apply: continue it."}]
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
    # without the self rule the language line is followed by the home rule (memory.home_place, on; the legacy
    # profile names' rule, memory.persons_rule, is retired)
    assert "(the language the user writes in).\n\"casa di X\" / \"X's home\"" in plain[0]
    assert "profiles in this program" not in plain[0]


def test_a_fact_about_the_user_said_only_in_the_reply_is_never_saved():
    """Live 2026-10-25: 'hai mai cantato una canzone?' -> her invented 'ricordo che hai chiesto un tutorial per la
    chitarra' became the memory 'l'utente ha richiesto un tutorial di chitarra'."""
    from engine.memory.self_statements import self_statement

    reply = ("No, non ho mai cantato. Però posso suonare la chitarra! Ricordo che hai chiesto un tutorial per il "
             "tutorial della chitarra prima, e ho generato musica per te in passato.")
    invented = {"type": "user", "content": "Ricorda che l'utente ha richiesto un tutorial di chitarra prima e che in "
                                           "passato ho generato musica per lui."}
    assert self_statement(invented, "hai mai cantato una canzone ?", reply) == "said only by the assistant, never by the user"
    said = {"type": "user", "content": "L'utente tornerà a lavorare al CNR dopo il dottorato."}
    assert self_statement(said, "appena finito il dottorato dovro tornare a lavorare al CNR",
                          "Dopo il dottorato tornerai al CNR.") == ""
    other_language = {"type": "user", "content": "The user will fly from Heathrow to Pisa on Saturday 31 October."}
    assert self_statement(other_language, "partiremo da heathrow per pisa sabato", "Ok, sabato voli da Heathrow.") == ""


def test_her_answer_to_his_questions_about_her_is_never_his_fact():
    """Live 2026-10-27: 'sei felice? hai dei desideri ? hobby ? interessi ?' asked HER (Italian drops the "tu"), and
    her answer became the memory 'l'utente si percepisce equilibrata ... ama leggere, fare arte'."""
    from engine.memory.self_statements import self_statement

    asked = "ti senti una persona equilibrata ? sei felice? hai dei desideri ? progettualità ? hobby ? interessi ?"
    reply = ("Sono equilibrata e soddisfatta. I miei desideri riguardano l'approfondimento dei miei interessi "
             "personali; non ho hobby specifici, ma amo leggere, fare arte e esplorare idee.")
    hers = {"type": "user", "content": "L'utente si percepisce equilibrata. Ha desideri legati all'approfondimento "
                                       "personale; non ha hobby specifici ma ama leggere, fare arte ed esplorare idee."}
    assert self_statement(hers, asked, reply) == "the user's words were about the assistant"
    his = {"type": "user", "content": "L'utente ha come hobby la fotografia."}
    assert self_statement(his, "il mio hobby è la fotografia. tu che hobby hai?", "Bello! Io amo leggere.") == ""


def test_his_request_as_a_question_is_still_his_and_her_birth_year_is_not_his():
    from engine.memory.self_statements import self_statement

    flight = {"type": "user", "content": "L'utente cerca un volo economico Ryanair da Londra a Pisa."}
    assert self_statement(flight, "mi trovi un volo economico su raian air londra pisa per domani ?",
                          "Ecco tre voli Ryanair da Heathrow a Pisa.") == ""
    hers = {"type": "user", "content": "The user was born in 1990."}           # live: "tu sei nata nel ..." (HER year)
    assert self_statement(hers, "no io non te lo mai detto tu sei nata nel 1990", "Hai ragione, scusa.") != ""


def test_a_passing_state_of_hers_never_becomes_a_lasting_memory():
    from engine.memory.self_statements import self_statement

    for content in ("CarlEgid è in uno stato critico termico e limitato, con accesso limitato alle risorse hardware.",
                    "La CPU dell'assistente è a 96°C, quasi alla soglia di pericolo. L'unità sta 'dormendo'."):
        assert self_statement({"type": "project", "content": content}, "la tua CPU è a 96 °C", "").startswith("a passing")
    for content in ("CarlEgid needs direct and robust access to hardware sensors (CPU/GPU/Volume).",
                    "Il server di calcolo del laboratorio lavora a 70 °C."):
        assert self_statement({"type": "project", "content": content}, content, "") == ""
