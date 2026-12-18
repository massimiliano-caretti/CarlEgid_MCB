"""
A correction kept as a GENERAL rule (engine/memory/correction_learner/generalise.py, learner.py refine):

  - a scripted model: a good general rewrite is kept (the memory says it, its content keeps the user's words, a card
    offers Keep general / Keep my words / Edit); a rewrite that names the triggering exchange's things is asked again
    once and then replaced by the user's words; a retry that is general is kept; a model failure keeps the user's
    sentence (the provisional rule as it was);
  - the card's choices rewrite the saved rule (Keep my words) or keep it (Keep general); an implicit correction's
    proposal shows both wordings;
  - a seeded fuzz over correction sentences in Italian and English with every kind of model answer: the user's words
    are never lost, the rule is never empty and never names a thing that only the exchange named.
"""

from __future__ import annotations

import asyncio
import json
import random
from types import SimpleNamespace

import pytest

from engine.memory.correction_learner import CorrectionLearner, confirm_rule_proposal
from engine.memory.correction_learner import generalise as g
from engine.memory.proposals import PENDING, proposal_store
from tests.unit.security.permissions.test_guard_and_learning import offline_embeddings

PREVIOUS = "Ecco la scena 3D del cavallo che corre sul prato al tramonto."
REPLY = "Va bene, sistemo il cavallo."
USER = "Le zampe del cavallo galleggiano. D'ora in poi nelle scene 3D gli oggetti devono toccare il terreno."
OWN = "Nelle scene 3D gli oggetti devono toccare il terreno."
GENERAL = "In ogni scena 3D, tutti gli oggetti devono poggiare sul terreno."
INSTANCE = "Il cavallo deve poggiare le zampe sul prato."


def answer(rule: str | None = None, durable: bool = True) -> str:
    data = {"durable": durable, "rule": rule, "why": "Lo ha chiesto l'utente.", "how_to_apply": "Sempre.",
            "scope": "user"} if durable else {"durable": False}
    return json.dumps(data, ensure_ascii=False)


def scripted(services, answers: list):
    """The learner with a model that gives `answers` in order (an Exception is raised); the prompts it got."""
    offline_embeddings(services)
    prompts: list[str] = []

    async def chat(model, messages, tools=None, think=None, options=None):
        prompts.append(messages[-1]["content"])
        reply = answers.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return {"content": reply}

    async def run_aux(aux_model, job, **kwargs):
        return await job(SimpleNamespace(model=aux_model, options={}, runnable=True, prefix=None))

    services.ollama.chat = chat
    services.residency.run_aux = run_aux
    services.settings.memory.implicit_corrections = "propose"
    return CorrectionLearner(services), prompts


def learn(services, learner, user_text=USER, previous=PREVIOUS, reply=REPLY):
    """One turn of a chat: the rule saved before the answer, then the background rewrite; (chat, events, result)."""
    events, jobs = [], []

    async def emit(event):
        events.append(event)

    async def scenario():
        cid = services.conversations.create_conversation(user_id=None)["id"]
        services.conversations.add_message(cid, "assistant", previous)
        services.conversations.add_message(cid, "user", user_text)
        await learner.before_turn(cid, user_text, emit, None, True)
        services.conversations.add_message(cid, "assistant", reply)
        await learner.after_turn(cid, user_text, reply, emit, None, None, None, "", jobs.append)
        return cid, await jobs[0]

    cid, result = asyncio.run(scenario())
    return cid, events, result


def feedback(services) -> list[dict]:
    return [m for m in services.long_term_memory.list_all(None) if m["type"] == "feedback"]


def pending(services) -> list[dict]:
    return proposal_store(services).list(None, PENDING, "rule")


# --------------------------------------------------------------------------- #
# The learner with a scripted model
# --------------------------------------------------------------------------- #

def test_a_good_general_rewrite_is_kept_and_offered_next_to_the_users_words(services):
    learner, prompts = scripted(services, [answer(GENERAL)])
    _, events, learned = learn(services, learner)
    (rule,) = feedback(services)
    assert rule["description"] == GENERAL and f'User\'s words: "{OWN}"' in rule["content"]
    assert learned.memory["id"] == rule["id"] and len(prompts) == 1          # no retry: one model call as before
    assert "every case of the same kind" in prompts[0]
    (card,) = pending(services)
    assert (card["text"], card["own_words"], card["rule_memory_id"]) == (GENERAL, OWN, rule["id"])
    assert [n.type for n in learner.take_notices(None)] == ["rule_proposal"]     # shown at the end of the next turn
    assert [e.data["rule"] for e in events if e.type == "memory_learned"] == [OWN]   # "Learned" first says his words


def test_a_rewrite_naming_the_case_is_asked_again_then_the_users_words_stay(services):
    learner, prompts = scripted(services, [answer(INSTANCE), answer("Il cavallo deve toccare il prato.")])
    learn(services, learner)
    (rule,) = feedback(services)
    assert rule["description"] == OWN and "cavallo" not in rule["content"].lower()
    assert len(prompts) == 2 and "cavallo" in prompts[1] and "belong only to this case" in prompts[1]
    assert pending(services) == []                                           # nothing to choose: his words


def test_a_general_retry_is_kept(services):
    learner, prompts = scripted(services, [answer(INSTANCE), json.dumps({"rule": GENERAL})])
    learn(services, learner)
    (rule,) = feedback(services)
    assert rule["description"] == GENERAL and len(prompts) == 2 and len(pending(services)) == 1


def test_a_model_failure_keeps_the_users_sentence(services):
    learner, prompts = scripted(services, [RuntimeError("model gone")])
    _, _, learned = learn(services, learner)
    (rule,) = feedback(services)
    assert learned is None and rule["description"] == OWN and pending(services) == []
    learner, prompts = scripted(services, [answer(INSTANCE), RuntimeError("model gone")])   # the retry fails
    learn(services, learner, user_text="D'ora in poi nei grafici metti sempre le unità sugli assi.")
    assert "Nei grafici metti sempre le unità sugli assi." in [m["description"] for m in feedback(services)]


def test_the_card_keeps_the_general_rule_or_the_users_words(services):
    learner, _ = scripted(services, [answer(GENERAL)])
    learn(services, learner)
    (card,) = pending(services)
    mine = asyncio.run(confirm_rule_proposal(services, card["id"], None, card["own_words"]))
    (rule,) = feedback(services)
    assert mine.memory["id"] == rule["id"] and rule["description"] == OWN
    assert f'User\'s words: "{OWN}"' not in rule["content"]                 # the rule is his words now
    assert proposal_store(services).get(card["id"])["status"] == "confirmed"
    learner, _ = scripted(services, [answer("In ogni grafico, metti le unità di misura sugli assi.")])
    learn(services, learner, user_text="D'ora in poi nei grafici metti sempre le unità sugli assi.",
          previous="Ecco il grafico delle vendite di Rossi nel 2024.")
    (card,) = pending(services)
    asyncio.run(confirm_rule_proposal(services, card["id"], None))          # Keep general
    assert "In ogni grafico, metti le unità di misura sugli assi." in [m["description"] for m in feedback(services)]


def test_an_implicit_correction_proposes_both_wordings(services):
    learner, _ = scripted(services, [answer("In ogni tabella, metti le unità di misura nelle intestazioni.")])
    user = "No, non così. Metti le unità di misura nelle intestazioni delle tabelle."
    learn(services, learner, user_text=user, previous="Ecco la tabella dei consumi della Fiat Panda.")
    (card,) = pending(services)
    assert card["text"] == "In ogni tabella, metti le unità di misura nelle intestazioni."
    assert card["own_words"] == "Metti le unità di misura nelle intestazioni delle tabelle."
    assert "rule_memory_id" not in card and feedback(services) == []          # saved only when he confirms


# --------------------------------------------------------------------------- #
# The check, and a seeded fuzz
# --------------------------------------------------------------------------- #

def test_the_check_names_its_problems():
    exchange = [PREVIOUS, REPLY, USER]
    assert g.problems(GENERAL, OWN, exchange) == []
    assert g.problems(INSTANCE, OWN, exchange)[0].startswith("it names cavallo")
    assert "leaves out" in g.problems("Fai attenzione ai dettagli.", OWN, exchange)[0]
    assert "'not'" in g.problems("Use emojis in commit messages.", "Never use emojis in commit messages.", [])[0]
    assert g.problems("In every commit message, avoid emojis.", "Never use emojis in commit messages.", []) == []
    assert g.own_words("Remember it from now on.", "Commit messages in English. Remember it from now on.") == \
        "Commit messages in English. Remember it from now on."


CASES = [   # (the user's rule sentence, a general rewrite, the exchange's thing, language)
    ("D'ora in poi nelle scene 3D gli oggetti devono toccare il terreno.",
     "In ogni scena 3D, gli oggetti devono toccare il terreno.", "cavallo", "it"),
    ("D'ora in poi scrivi i commenti del codice in inglese.", "Scrivi sempre i commenti del codice in inglese.",
     "parser", "it"),
    ("La prossima volta metti le unità di misura sugli assi dei grafici.",
     "In ogni grafico, metti le unità di misura sugli assi.", "vendite", "it"),
    ("Non usare mai le emoji nei messaggi di commit.", "In ogni messaggio di commit, non usare emoji.", "fattura",
     "it"),
    ("Ricordati sempre di controllare data e orario prima di rispondere.",
     "Prima di ogni risposta, controlla sempre data e orario.", "treno", "it"),
    ("From now on, keep every object on the ground in 3D scenes.",
     "In any 3D scene, keep every object on the ground.", "horse", "en"),
    ("Next time, write the docstrings in English.", "Always write docstrings in English.", "invoice", "en"),
    ("Never use tabs for indentation in Python files.", "In every Python file, never indent with tabs.",
     "billing", "en"),
    ("Stop adding emojis to the commit messages.", "Never put emojis in commit messages.", "Rossi", "en"),
    ("Going forward, put the units on the chart axes.", "In every chart, put the units on the axes.", "revenue",
     "en"),
]


def bad_answers(case, rng):
    sentence, general, thing, language = case
    own = g.own_words(sentence, sentence)
    the = "il" if language == "it" else "the"
    return [
        lambda: answer(general),                                              # a good rewrite
        lambda: answer(f"{general[:-1]} for {the} {thing}."),                 # names the case
        lambda: answer(f"{the.capitalize()} {thing} {own[0].lower()}{own[1:]}"),
        lambda: answer(""),                                                   # empty rule
        lambda: answer(durable=False),                                        # not durable
        lambda: "not json at all",                                            # garbage
        lambda: answer("Be careful with the details."),                       # drops his words
        lambda: answer(" ".join(["Always"] + own.split() * 6)),                # far too long
        lambda: answer(own.replace("Non ", "").replace("Never ", "").replace("never ", "").replace("Stop ", "")),
        lambda: RuntimeError("timeout"),                                      # the model fails
        lambda: json.dumps({"rule": f"{thing} {rng.choice(['sempre', 'always'])}"}),
    ]


@pytest.mark.parametrize("seed", [7, 2026, 1218])
def test_fuzz_never_loses_the_users_words_never_empty_never_the_case(seed):
    rng = random.Random(seed)

    async def run_case(case, first, second):
        sentence, _, thing, language = case
        filler = "Ecco il risultato per" if language == "it" else "Here is the result for"
        exchange = [f"{filler} {thing}: {rng.choice(['done', 'fatto'])}.", f"Ok, {thing}.", sentence]
        own = g.own_words(sentence, sentence)
        answers = [second]

        async def ask(prompt):
            reply = answers.pop(0)()
            if isinstance(reply, Exception):
                raise reply
            return reply

        reply = first()
        data = None if isinstance(reply, Exception) else g.parse_rule(reply)
        return own, thing, await g.settle(data, own, exchange, ask)

    checked = 0
    for _ in range(150):
        case = rng.choice(CASES)
        options = bad_answers(case, rng)
        own, thing, data = asyncio.run(run_case(case, rng.choice(options), rng.choice(options)))
        if data is None or not data.get("durable") or not str(data.get("rule") or "").strip():
            continue                                    # no rule: nothing saved, as before (learner.py _apply)
        checked += 1
        rule = data["rule"]
        assert rule.strip() and data["own_words"] == own, (case, data)
        assert g.fold(thing) not in g.words(rule), (case, data)
        assert not g.instance_terms(rule, own, [thing]), (case, data)
        assert data["generalised"] or rule == own, (case, data)
        assert not g.problems(rule, own, [thing]) or rule == own, (case, data)
    assert checked >= 60
