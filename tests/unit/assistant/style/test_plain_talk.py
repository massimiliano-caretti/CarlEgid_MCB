"""
Plain conversation (agent.plain_conversation, off by default; engine/assistant/style/plain_talk.py):

  - off: the prompt fields, every stable prompt and every answer exactly as before;
  - the rules only in the owner's personal turns (never coding, plan, a custom agent, autonomous or network), short
    (a token bound);
  - a turn of phrase the assistant repeats across the chat is detected (the user's own words do not count);
  - the ritual closing question is found and removed, a specific question never; asking back after the user's "how are
    you?" stays;
  - the loop's hook and multi-turn chats through the real runner.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.agents.prompts.prompts import DOMAIN_GUIDE, PromptContext, build_orchestrator_prompt
from engine.assistant.style import assistant_identity, plain_talk
from engine.llm.context.context_builder import estimate_text_tokens

RULES = plain_talk.RULES


def fake_services(plain=True, messages=()):
    store = SimpleNamespace(list_messages=lambda conversation: list(messages))
    return SimpleNamespace(settings=SimpleNamespace(agent=SimpleNamespace(
        plain_conversation=plain, assistant_gender="neutral")), conversations=store)


def request(**fields):
    return SimpleNamespace(**{"autonomous": False, "restricted": False, "self_owner": False, **fields})


def stable(tmp_path, **fields) -> str:
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=tmp_path, computer_access=False)
    return build_orchestrator_prompt(PromptContext(**{**base, **fields})).stable


# --------------------------------------------------------------------------- #
# Off, and where the rules go
# --------------------------------------------------------------------------- #

def test_off_by_default_and_the_prompt_fields_unchanged(services, tmp_path):
    assert services.settings.agent.plain_conversation is False
    assert plain_talk.rules_for(services, True) == ""
    fields = assistant_identity.prompt_fields(services, request(), False, False)
    assert fields["personal_identity"] == ""
    off = fake_services(plain=False)
    assert assistant_identity.personal_identity(off, request(), False, False) == ""
    assert RULES not in stable(tmp_path) and RULES not in stable(tmp_path, coding_task=True)


def test_the_rules_only_in_the_owners_personal_turns():
    on = fake_services()
    assert assistant_identity.personal_identity(on, request(), False, False) == RULES
    for case in (dict(coding=True), dict(plan=True), dict(agent_definition=object()),
                 dict(request=request(autonomous=True)), dict(request=request(restricted=True))):
        args = {"request": request(), "coding": False, "plan": False, "agent_definition": None, **case}
        assert assistant_identity.personal_identity(on, **args) == "", case


def test_the_rules_sit_where_conversation_and_coding_part_and_stay_short(tmp_path):
    on, off = stable(tmp_path, personal_identity=RULES), stable(tmp_path)
    assert on == off.replace(DOMAIN_GUIDE, f"{RULES}\n\n{DOMAIN_GUIDE}", 1)
    assert stable(tmp_path, coding_task=True).startswith(on.split(RULES)[0])     # the shared start: unchanged
    assert estimate_text_tokens(RULES) <= 180                                    # the cost of the switch, when on
    for words in ("no metaphors", "About as long as their message", "Never reuse an image",
                  "No ritual closing question", "never yours", "like hearing about"):
        assert words in RULES


# --------------------------------------------------------------------------- #
# A repeated turn of phrase
# --------------------------------------------------------------------------- #

def test_a_repeated_turn_of_phrase_is_detected_and_the_users_words_do_not_count():
    previous = ["Oggi la bussola della fantasia mi tiene allegra.", "Ho letto un articolo sui vulcani."]
    assert plain_talk.repeated("Sento ancora la bussola della fantasia.", previous, []) == ["bussola fantasia"]
    assert plain_talk.repeated("Sento ancora la bussola della fantasia.", previous,
                               ["parliamo della bussola della fantasia"]) == []          # the user said it first
    assert plain_talk.repeated("Domani piove, meglio restare a casa.", previous, []) == []
    assert plain_talk.repeated("anything", [], []) == []


# --------------------------------------------------------------------------- #
# The ritual closing question
# --------------------------------------------------------------------------- #

def test_the_ritual_closing_question_is_removed_and_a_real_question_kept():
    cases = {"Oggi ho riordinato i miei appunti.\n\nE tu, Marco, come stai? 😊": "Oggi ho riordinato i miei appunti.",
             "Tutto tranquillo qui. Come stai tu?": "Tutto tranquillo qui.",
             "Ho finito la lettura. E tu?": "Ho finito la lettura.",
             "I finished reading. How about you?": "I finished reading.",
             "J'ai fini. Et toi ?": "J'ai fini.",
             "Ich bin fertig. Und du?": "Ich bin fertig.",
             "Bene. Allora, come va la tua giornata?": "Bene."}
    for text, expected in cases.items():
        assert plain_talk.ritual_close(text, ["Marco Rossi"]) == (expected, True), text
    for text in ("Ho letto il tuo messaggio. Il concerto di sabato è alle nove o alle dieci?",
                 "Cosa ne pensi della seconda opzione?", "Va bene, lo faccio.", ""):
        assert plain_talk.ritual_close(text) == (text, False), text
    assert plain_talk.ritual_close("Come stai?") == ("Come stai?", True)               # nothing else: kept
    assert plain_talk.ritual_close("Bene, grazie. E tu?", owner_asked=True) == ("Bene, grazie. E tu?", True)


# --------------------------------------------------------------------------- #
# The loop's hook
# --------------------------------------------------------------------------- #

class Context:
    def __init__(self):
        self.conversation_id, self.user_id, self.plan_mode, self.delegation_depth = "c1", None, False, 0
        self.events = []

    async def emit(self, event):
        self.events.append(event)


def fake_loop(messages, plain=True, prompt=RULES, coding=False):
    return SimpleNamespace(_services=fake_services(plain=plain, messages=messages), _ctx=Context(),
                           _config=SimpleNamespace(stream_to_user=True, coding=coding,
                                                   model=SimpleNamespace(name="m")),
                           _stable_prompt=prompt, _turn_note="", _trace=None)


def test_the_hook_strips_the_ritual_question_and_logs_a_repetition(caplog):
    history = [{"role": "user", "content": "ciao"}, {"role": "assistant", "content": "La bussola della fantasia."},
               {"role": "user", "content": "ho finito il turno"}]
    loop = fake_loop(history)
    turn = SimpleNamespace(content="Bene, riposati un po'. E tu come stai?")
    new = asyncio.run(plain_talk.review(loop, turn, "m1"))
    assert new != "m1" and turn.content == "Bene, riposati un po'."
    turn = SimpleNamespace(content="Ancora la bussola della fantasia oggi.")
    with caplog.at_level("INFO"):
        assert asyncio.run(plain_talk.review(fake_loop(history), turn, "m2")) == "m2"
    assert turn.content == "Ancora la bussola della fantasia oggi." and "repeated 1" in caplog.text
    for loop in (fake_loop(history, plain=False), fake_loop(history, prompt="coding prompt"),
                 fake_loop(history, coding=True)):
        turn = SimpleNamespace(content="Fatto. E tu?")
        assert asyncio.run(plain_talk.review(loop, turn, "m3")) == "m3" and turn.content == "Fatto. E tu?"
    asked = [{"role": "user", "content": "ciao, come stai?"}]
    turn = SimpleNamespace(content="Bene, grazie. E tu?")
    assert asyncio.run(plain_talk.review(fake_loop(asked), turn, "m4")) == "m4" and turn.content.endswith("E tu?")


# --------------------------------------------------------------------------- #
# Through the ChatRunner, several turns
# --------------------------------------------------------------------------- #

def test_runner_personal_turns_get_the_rules_and_lose_the_ritual_question(services, tmp_path, monkeypatch):
    from tests.unit.agents.chat.test_agents_turns import first_request, new_chat, setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.domains.framework.test_framework_on_demand import _turn

    project, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False
    services.settings.agent.plain_conversation = True

    def system(conversation, text, **options):
        start = len(seen)
        _turn(runner, fake, conversation, text, **options)
        return first_request(seen, start)["messages"][0]["content"]

    def answer(conversation, text, reply):
        from engine.agents.chat.runner import ChatTurnRequest
        from tests.unit.agents.strategy.test_requirements_attempts import drain

        fake.scripts = [{"message": {"content": reply}, "done": True}]
        asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=text,
                                                             model=MODEL, language="it", verification="light"))))
        return [item["content"] for item in services.conversations.list_messages(conversation["id"])
                if item["role"] == "assistant"][-1]

    owner = services.conversations.create_conversation(model=MODEL)
    assert RULES in system(owner, "ciao, ho finito il turno")
    assert answer(owner, "sono stanco", "Riposati, hai lavorato tanto. E tu come stai?") == \
        "Riposati, hai lavorato tanto."
    assert answer(owner, "domani ho la riunione", "Allora prepara le slide stasera. Quale parte ti preoccupa?") == \
        "Allora prepara le slide stasera. Quale parte ti preoccupa?"                 # a specific question: kept
    stable_one = system(owner, "va bene")
    assert RULES in stable_one and stable_one == system(owner, "grazie")          # cache-stable across turns
    network = system(services.conversations.create_conversation(model=MODEL, user_id="lan-user"), "ciao",
                     user_id="lan-user", restricted=True, computer_access=False)
    assert RULES not in network
    coding = system(new_chat(services, project), "Fix the bug in calc.py: average() crashes on an empty list")
    assert RULES not in coding
    services.settings.agent.plain_conversation = False
    assert RULES not in system(services.conversations.create_conversation(model=MODEL), "ciao")
