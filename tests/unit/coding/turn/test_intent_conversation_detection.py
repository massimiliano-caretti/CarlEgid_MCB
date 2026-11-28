"""
Conversation or coding in a chat bound to a code folder (agent.conversation_detection,
engine/coding/turn/conversation_detection.py):
  - a table of realistic messages (Italian / English, short anonymised excerpts of real chats) with the previous turn's
    kind and the expected kind: everyday questions, small talk, follow-ups of a coding turn, changes of subject,
    ambiguous messages (coding, as before);
  - the project's file names, the embedding tie-break, the previous turn read from the run;
  - ChatRunner, multi-turn: a coding turn, then a question about buying hardware (no code tools, no coding prompt,
    the conversation note, the decision on the run), then back to the code (coding again, folder still attached);
  - off: the classification is never made and the prompts are those of the coding turn as before.
"""

from __future__ import annotations

import asyncio

import pytest

from engine.coding.turn import conversation_detection as cd
from engine.coding.turn.conversation_detection import CODING, CONVERSATION, MEDIA, classify

# (message, previous turn kind, expected kind)
CASES = [
    # Small talk and everyday questions (the real chat: location, weather, a pub, buying Macs)
    ("ciao", "", CONVERSATION),
    ("come va ?", CONVERSATION, CONVERSATION),
    ("grazie mille!", CODING, CONVERSATION),
    ("thanks, that's great", CODING, CONVERSATION),
    ("dimmi dove siamo in che città ?", CONVERSATION, CONVERSATION),
    ("voglio sapere con un grafico la temperatura la pioggia il vento e l'umidità qui", "", CONVERSATION),
    ("mi trovi un pub a oxford che ha un nome simile a turfo", CONVERSATION, CONVERSATION),
    ("maypole mi fai vedere dove si trova ?", CONVERSATION, CONVERSATION),
    ("https://www.apple.com/it/shop/buy-mac/mac-studio per mettere 4 mac studio a stella con thunderbolt "
     "cosa devo acquistare ?", CONVERSATION, CONVERSATION),
    ("hai allucinato parecchio non serve hub ti ho passato un link dove 256gb di ram e il costo è inferiore "
     "bastano 3 cavi thunderbolt per collegare i 4 mac", CONVERSATION, CONVERSATION),
    ("which laptop should I buy for machine learning?", "", CONVERSATION),
    ("what's the weather in London tomorrow?", CODING, CONVERSATION),
    ("che tempo fa domani a Londra?", CODING, CONVERSATION),
    ("raccontami una barzelletta", "", CONVERSATION),
    ("e quanto costa spedirlo in Italia?", CONVERSATION, CONVERSATION),
    ("mi trovi un pub a oxford con un nome simile a turfo", CODING, CONVERSATION),
    ("ciao sei pronto ?", "", CONVERSATION),
    # About the code: stays coding exactly as before
    ("Fix the bug in calc.py: average() crashes on an empty list", "", CODING),
    ("come funziona il login?", "", CODING),
    ("non funziona più il pulsante invia", CONVERSATION, CODING),
    ("la chat si blocca quando invio una foto", "", CODING),
    ("e adesso torniamo al codice: aggiungi un test", CONVERSATION, CODING),
    ("Traceback (most recent call last):\n  File \"app.py\", line 3, in <module>", CONVERSATION, CODING),
    ("guarda engine/llm/model_router.py", CONVERSATION, CODING),
    ("perché `load_settings()` ignora il file locale?", CONVERSATION, CODING),
    ("rename parse_date to parse_day everywhere", "", CODING),
    ("the tests fail after the last change", CONVERSATION, CODING),
    ("controlla la issue su https://github.com/example/repo/issues/12", CONVERSATION, CODING),
    # Follow-ups of a coding turn: answers to its question, short continuations
    ("ok", CODING, CODING),
    ("sì procedi", CODING, CODING),
    ("anche per median", CODING, CODING),
    ("the price should include VAT", CODING, CODING),         # one everyday word is not a change of subject
    ("aggiungi una mappa nella pagina dei contatti", CODING, CODING),
    # Ambiguous with no history: coding, as before
    ("perché l'avvio è così lento?", "", CODING),
    ("what does this do?", "", CODING),
    # Media requests: as before (not coding)
    ("genera un'immagine di un gatto", CODING, MEDIA),
]


@pytest.mark.parametrize("message,previous,expected", CASES)
def test_message_table(message, previous, expected):
    assert classify(message, previous_kind=previous).kind == expected


def test_false_friends_and_reasons():
    assert classify("mi serve il codice fiscale di mia madre per prenotare un volo").kind == CONVERSATION
    decided = classify("ciao")
    assert decided.reason == cd.R_CHITCHAT and not decided.unsure
    assert classify("what does this do?").unsure


def test_project_names_and_folder_name(tmp_path):
    project = tmp_path / "weather_station"
    (project / "billing").mkdir(parents=True)
    (project / "billing" / "invoice_totals.py").write_text("x = 1\n")
    (project / "node_modules" / "ignored").mkdir(parents=True)
    (project / "node_modules" / "ignored" / "secretname.js").write_text("")
    names = cd.project_vocabulary(project)
    assert {"billing", "invoice", "totals"} <= names and "secretname" not in names
    # A name of the project decides an otherwise unsure message; the folder's own name is a code signal
    assert classify("dove calcoliamo gli invoice?", project_names=names).reason == cd.R_PROJECT_NAMES
    assert classify("dove calcoliamo gli invoice?").unsure
    words = cd.project_name_words(project)
    assert classify("com'è messo weather_station oggi?", project_name_words=words).kind == CODING
    assert cd.project_vocabulary(None) == frozenset()


def test_embedding_tie_break():
    def services_with(vector_of):
        async def embed(model, texts):
            return [vector_of(text) for text in texts]
        from types import SimpleNamespace
        return SimpleNamespace(ollama=SimpleNamespace(embed=embed),
                               settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb-test")))

    cd._example_vectors.clear()
    near_chat = services_with(lambda t: [1.0, 0.0] if t in cd.CONVERSATION_EXAMPLES or t == "q" else [0.0, 1.0])
    decided = asyncio.run(cd.embedding_tie_break(near_chat, "q"))
    assert decided.kind == CONVERSATION and decided.scores == {"coding": 0.0, "conversation": 1.0}
    cd._example_vectors.clear()
    even = services_with(lambda t: [1.0, 1.0])                 # no clear margin: coding, as before
    assert asyncio.run(cd.embedding_tie_break(even, "q")).kind == CODING
    cd._example_vectors.clear()

    async def broken(model, texts):
        raise RuntimeError("no embedding model")
    from types import SimpleNamespace
    down = SimpleNamespace(ollama=SimpleNamespace(embed=broken),
                           settings=SimpleNamespace(memory=SimpleNamespace(embedding_model="emb-test")))
    assert asyncio.run(cd.embedding_tie_break(down, "q")) is None
    cd._example_vectors.clear()


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn
# --------------------------------------------------------------------------- #

HARDWARE = "quale Mac Studio devo comprare per collegarne 4 con Thunderbolt? bastano i cavi?"
BACK_TO_CODE = "torniamo al codice: aggiungi un test per average in calc.py"


def setup(services, tmp_path, enabled=True):
    from tests.unit.agents.chat.test_workflow_examples import make_project, runner_with_small_model

    project = make_project(tmp_path)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    services.settings.agent.conversation_detection = enabled
    selected: list[dict] = []
    original = services.tool_selector.select

    async def select(*args, **kwargs):
        selected.append(kwargs)
        return await original(*args, **kwargs)

    services.tool_selector.select = select
    return project, runner, fake, selected


def chat(services, project):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    conversation = services.conversations.create_conversation(model=MODEL)
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)
    return conversation


def turn(runner, fake, conversation, message, script):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    fake.scripts = list(script)
    start = len(fake.calls)
    events = asyncio.run(drain(runner.stream_turn(ChatTurnRequest(
        conversation_id=conversation["id"], message=message, model=MODEL, language="en", verification="off"))))
    return fake.calls[start:], events


def kinds_of(runner, conversation_id):
    runs = runner.task_store.runs(conversation_id)
    parts = [(runner.task_store.state(run["id"]).get(cd.PART) or {}).get("kind") for run in runs]
    decisions = [[e for e in runner.task_store.events(run["id"]) if e["kind"] == "decision"
                  and e.get("type") == cd.PART] for run in runs]
    return parts, decisions


def test_chat_coding_then_hardware_then_code(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call, system_text

    project, runner, fake, selected = setup(services, tmp_path)
    conversation = chat(services, project)
    answer = {"message": {"content": "Done."}, "done": True}
    first, _ = turn(runner, fake, conversation, "Fix the bug in calc.py: average() crashes on an empty list",
                    [call("read_file", path="calc.py"), answer])
    second, events = turn(runner, fake, conversation, HARDWARE,
                          [{"message": {"content": "Quattro Mac Studio e tre cavi Thunderbolt 5: bastano."}, "done": True}])   # names both parts: multi_part.py compares words
    third, _ = turn(runner, fake, conversation, BACK_TO_CODE, [call("read_file", path="calc.py"), answer])

    assert [kwargs.get("coding") for kwargs in selected] == [True, False, True]
    assert "## Coding mode" in system_text(first[0]) and cd.CONVERSATION_NOTE not in system_text(first[0])
    assert "## Coding mode" not in system_text(second[0]) and cd.CONVERSATION_NOTE in system_text(second[0])
    assert len(second) == 1                                              # answered directly, no file read
    assert any(e.get("type") == "status" and "Conversation" in str(e.get("text") or e.get("message") or e)
               for e in events)
    # Back to the code: coding prompt again; the note stays only where it was, with the hardware question (history)
    assert "## Coding mode" in system_text(third[0]) and system_text(third[0]).count(cd.CONVERSATION_NOTE) == 1
    assert system_text(third[0]).index(cd.CONVERSATION_NOTE) < system_text(third[0]).index("Quattro Mac Studio")
    assert str(project) in system_text(second[0])                        # the folder stays attached
    assert services.conversations.get_conversation(conversation["id"])["code_folder"] == str(project)
    parts, decisions = kinds_of(runner, conversation["id"])
    assert parts == [CODING, CONVERSATION, CODING]
    assert [d[0]["reason"] for d in decisions] == [cd.R_CODE, cd.R_TOPIC_CHANGE, cd.R_CODE]


def test_follow_up_of_a_coding_turn_stays_coding(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import call

    project, runner, fake, selected = setup(services, tmp_path)
    conversation = chat(services, project)
    answer = {"message": {"content": "Shall I also fix median?"}, "done": True}
    turn(runner, fake, conversation, "Fix the bug in calc.py", [call("read_file", path="calc.py"), answer])
    turn(runner, fake, conversation, "sì, procedi", [answer])
    assert [kwargs.get("coding") for kwargs in selected] == [True, True]
    parts, decisions = kinds_of(runner, conversation["id"])
    assert parts == [CODING, CODING] and decisions[1][0]["reason"] == cd.R_FOLLOW_UP


def test_off_classifies_nothing_and_keeps_the_coding_prompt(services, tmp_path, monkeypatch):
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    answer = [{"message": {"content": "Four Mac Studio."}, "done": True}]
    project, runner, fake, selected = setup(services, tmp_path, enabled=False)

    async def never(*args, **kwargs):
        raise AssertionError("classification made with the setting off")

    off_chat = chat(services, project)
    with monkeypatch.context() as patch:
        patch.setattr(cd, "classify", never)
        patch.setattr(cd, "embedding_tie_break", never)
        off, _ = turn(runner, fake, off_chat, HARDWARE, answer)
    assert selected[-1].get("coding") is True and "## Coding mode" in system_text(off[0])
    assert kinds_of(runner, off_chat["id"])[0] == [None]
    # The same request on a code message with the setting on: the classification adds nothing to the prompts
    services.settings.agent.conversation_detection = True
    on_chat = chat(services, project)
    on, _ = turn(runner, fake, on_chat, "Fix the bug in calc.py, then " + HARDWARE, answer)
    services.settings.agent.conversation_detection = False
    plain_chat = chat(services, project)
    plain, _ = turn(runner, fake, plain_chat, "Fix the bug in calc.py, then " + HARDWARE, answer)
    ids = (on_chat["id"], plain_chat["id"])
    assert [stable(system_text(m), *ids) for m in on] == [stable(system_text(m), *ids) for m in plain]
