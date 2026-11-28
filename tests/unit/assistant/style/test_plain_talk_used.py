"""
Plain conversation's B2, PREVENTED (agent.plain_conversation; engine/assistant/style/plain_talk.used / used_note):
the turn note of a personal turn names the few turns of phrase she already used in this chat.

  - the selection: the repeated ones first, then her last answers', never his words, one phrase per word, bounded;
  - only personal turns with the setting on (never coding, plan, a custom agent, autonomous or network); nothing on
    her first answer;
  - through the real chat runner, several turns: the line is in the turn note (the last message), never in the
    stable system prompt (cache-stable across turns); off = every request byte-identical;
  - the B2 detection after the answer is unchanged (test_plain_talk.py).
The texts are synthetic (no owner text).
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.assistant.style import plain_talk
from tests.unit.assistant.style.test_plain_talk import fake_services, request

FLAME = "Oggi la fiamma della curiosità mi tiene sveglia."
VOLCANO = "Ho letto un articolo sui vulcani islandesi."


def test_the_repeated_phrases_first_then_the_last_answers():
    previous = [FLAME, "Sento ancora la fiamma della curiosità, stamattina.", VOLCANO, "Domani piove forte."]
    found = plain_talk.used(previous, [])
    assert found == ["fiamma della curiosità", "Domani piove", "letto un articolo", "vulcani islandesi"]
    # used twice first; then the last RECENT answers, the newest first; "piove forte" shares "piove": left out
    assert all(len(item) <= plain_talk.USED_CHARS for item in found) and len(found) <= plain_talk.USED_MAX


def test_his_words_never_and_one_phrase_per_word_and_the_bound():
    assert plain_talk.used([FLAME], ["parliamo della fiamma della curiosità"]) == ["curiosità mi tiene sveglia"]
    letters = "abcdefghijklmnopqrstuvwxyz"
    many = [" ".join(f"{letters[i]}{letters[i]}ronde {letters[i]}{letters[i]}vento" for i in range(start, start + 5)) + "."
            for start in (0, 5, 10)]
    assert len(plain_talk.used(many, [])) == plain_talk.USED_MAX
    words = [word for phrase in plain_talk.used([FLAME, VOLCANO], []) for word in phrase.lower().split()]
    content = [word for word in words if len(word) >= plain_talk.MIN_WORD and word not in plain_talk.FUNCTION]
    assert len(content) == len(set(content))                       # one phrase per word
    assert plain_talk.used([], []) == []
    old = ["Il mare d'inverno è calmo."] + ["Va bene."] * plain_talk.RECENT  # once, and not recent: not named
    assert plain_talk.used(old, []) == []


def test_the_note_only_in_personal_turns_with_the_setting_on():
    history = [{"role": "user", "content": "ciao"}, {"role": "assistant", "content": FLAME},
               {"role": "user", "content": "e poi?"}]
    on = fake_services(messages=history)
    line = plain_talk.used_note(on, request(), False, False, None, "c1")
    assert line == plain_talk.USED_LINE.format(phrases='"fiamma della curiosità"')   # "curiosità" already named
    assert plain_talk.used_note(fake_services(plain=False, messages=history), request(), False, False, None, "c1") == ""
    for args in ((True, False, None), (False, True, None), (False, False, object())):
        assert plain_talk.used_note(on, request(), *args, "c1") == ""
    assert plain_talk.used_note(on, request(autonomous=True), False, False, None, "c1") == ""
    assert plain_talk.used_note(on, request(), False, False, None, None) == ""
    first = fake_services(messages=[{"role": "user", "content": "ciao"}])
    assert plain_talk.used_note(first, request(), False, False, None, "c1") == ""
    broken = SimpleNamespace(settings=on.settings, conversations=None)
    assert plain_talk.used_note(broken, request(), False, False, None, "c1") == ""          # never raises


def test_through_the_chat_runner_several_turns(services, tmp_path, monkeypatch):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.chat.test_agents_turns import first_request, setup
    from tests.unit.agents.chat.test_workflow_examples import MODEL
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    _, runner, fake, seen = setup(services, tmp_path, monkeypatch)
    services.settings.agent.domain_agents = False

    def chat(plain):
        services.settings.agent.plain_conversation = plain
        conversation = services.conversations.create_conversation(model=MODEL)
        requests = []
        for text, reply in (("ciao", FLAME), ("e poi?", "Sento ancora la fiamma della curiosità."),
                            ("dimmi altro", VOLCANO), ("ok", "Va bene.")):
            start = len(seen)
            fake.scripts = [{"message": {"content": reply}, "done": True}]
            asyncio.run(drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=text,
                                                                 model=MODEL, language="it", verification="light"))))
            requests.append(first_request(seen, start)["messages"])
        return requests

    on = chat(True)
    notes = ["\n".join(str(item.get("content") or "") for item in messages[1:]) for messages in on]
    assert "Turns of phrase you already used" not in notes[0]                       # her first answer: nothing
    assert '"fiamma della curiosità"' in notes[1] and '"fiamma della curiosità"' in notes[3]
    assert '"letto un articolo", "vulcani islandesi"' in notes[3]
    assert all("Turns of phrase you already used" not in messages[0]["content"] for messages in on)
    assert len({messages[0]["content"] for messages in on[1:]}) == 1                # the stable prompt holds
    off = chat(False)
    assert all("Turns of phrase you already used" not in str(messages) for messages in off)
