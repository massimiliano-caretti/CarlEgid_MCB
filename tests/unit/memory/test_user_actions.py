"""
"To do for you" (engine/memory/user_actions/): the things the USER has to do.

Tool, hand-off detector (Italian, English, French, Chinese; no false positives on ordinary answers), proposals vs
direct creation ("ricordamelo"), done / dismiss / snooze, per-user isolation, once-a-day reminders, auto-detection of
done items (fake Ollama tuning status, a program on PATH), the one-time seed, the routes, and a MULTI-TURN chat through
the real ChatRunner with a fake model: turn 1 hands over a sudo command -> proposal card; the user adds it; a second
turn of the same chat still works with the card in the history; the first turn of a new chat asking "cosa mi resta da
fare?" sees the open item in its turn note, fixed for the whole turn (prefix-cache contract).
"""

from __future__ import annotations

import asyncio
import json
import os
import stat
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.memory import user_actions as ua
from engine.memory.user_actions import (
    DISMISSED, DONE, OPEN, PROPOSED, UserActionStore, detect_handoffs, is_remind_request, is_todo_question,
)
from engine.tools.framework.base import ToolContext

SUDO_ANSWER_IT = ("Non posso eseguire comandi con sudo. Lancia questo comando nel terminale:\n\n"
                  "```bash\nsudo snap install kf6-core24 && sudo snap connect vlc:kf6-core24 kf6-core24\n```\n\n"
                  "Poi riavvia VLC.")
SUDO_COMMAND = "sudo snap install kf6-core24 && sudo snap connect vlc:kf6-core24 kf6-core24"


class Clock:
    def __init__(self, now: float | None = None):
        self.now = now or time.time()

    def __call__(self) -> float:
        return self.now


def context(services, user_id=None, conversation_id="c1", restricted=False) -> ToolContext:
    async def emit(event):
        return None
    return ToolContext(conversation_id=conversation_id, model_name="m", services=services, emit=emit,
                       user_id=user_id, restricted=restricted)


# --------------------------------------------------------------------------- #
# Detector
# --------------------------------------------------------------------------- #

def test_detector_finds_handoffs_in_several_languages():
    italian = detect_handoffs(SUDO_ANSWER_IT)
    assert len(italian) == 1 and italian[0]["command"] == SUDO_COMMAND and italian[0]["sudo"]
    assert "Lancia" in italian[0]["details"]

    english = detect_handoffs("I can't do this for you. You need to run the following in a terminal:\n"
                              "```\n$ scripts/install/ollama_tuning.sh --dry-run\n```")
    assert [h["command"] for h in english] == ["scripts/install/ollama_tuning.sh --dry-run"]       # prompt "$ " removed

    french = detect_handoffs("Pour corriger cela, exécutez la commande suivante :\n```sh\nsudo apt install ffmpeg\n```")
    assert french and french[0]["command"] == "sudo apt install ffmpeg"
    chinese = detect_handoffs("请运行以下命令：\n```bash\npip install requests\n```")
    assert chinese and chinese[0]["command"] == "pip install requests" and not chinese[0]["sudo"]

    inline = detect_handoffs("To fix it, use `sudo systemctl restart ollama` and try again.")
    assert inline and inline[0]["command"] == "sudo systemctl restart ollama"
    prose = detect_handoffs("You will need to sign in to your Google account yourself, I cannot do it.")
    assert prose and prose[0]["command"] == ""


@pytest.mark.parametrize("answer", [
    "Here is a Python function:\n```python\ndef add(a, b):\n    return a + b\n```\nIt returns the sum.",
    "La capitale della Francia è Parigi. Devi sapere che è una città molto bella.",
    "I ran the tests and they pass:\n```\n===== 5 passed in 0.3s =====\n```",
    "Ho installato il pacchetto e ora funziona. Ecco l'output:\n```\nSuccessfully installed numpy-2.0\n```",
    "You need to understand that recursion uses the stack.",
    "Example of a config file:\n```yaml\nport: 8080\n```\nRun the server and it reads this.",
    "The `git status` command shows the changes. Output:\n```bash\ngit status\nOn branch main\n```",
    "Voici un exemple en JavaScript :\n```js\nconsole.log('ciao')\n```",
    "",
])
def test_detector_ignores_ordinary_answers(answer):
    assert detect_handoffs(answer) == []


def test_remind_and_todo_question_patterns():
    assert is_remind_request("ok, ricordamelo") and is_remind_request("Please remind me about this")
    assert is_remind_request("Rappelle-moi de le faire") and is_remind_request("提醒我")
    assert not is_remind_request("Remind me tomorrow at 9 to call mum")       # a timed reminder: schedule_task
    assert not is_remind_request("come stai?")
    assert is_todo_question("cosa mi resta da fare?") and is_todo_question("What's left for me to do?")
    assert is_todo_question("¿Qué me queda?") and not is_todo_question("che tempo fa domani?")


def test_check_inferred_from_the_command():
    assert ua.infer_check("scripts/install/ollama_tuning.sh --dry-run") == {"kind": "ollama_tuning"}
    assert ua.infer_check(SUDO_COMMAND) == {"kind": "path", "path": "/snap/kf6-core24"}
    assert ua.infer_check("sudo apt install ffmpeg") == {"kind": "program", "name": "ffmpeg"}
    assert ua.infer_check("echo hello") is None


# --------------------------------------------------------------------------- #
# Store: statuses, snooze, isolation, reminders
# --------------------------------------------------------------------------- #

def test_store_status_snooze_duplicates_and_isolation(tmp_path):
    clock = Clock()
    store = UserActionStore(tmp_path / "ua.json", clock=clock)
    item, created = store.create("alice", "Install VLC runtime", command=SUDO_COMMAND, priority="high")
    assert created and item["status"] == OPEN and item["check"] == {"kind": "path", "path": "/snap/kf6-core24"}
    again, created = store.create("alice", "Other words", command=SUDO_COMMAND)
    assert not created and again["id"] == item["id"]                         # same command: no duplicate
    other, created = store.create("bob", "Install VLC runtime", command=SUDO_COMMAND)
    assert created and other["id"] != item["id"]                             # another user: own item
    assert [i["id"] for i in store.list("alice")] == [item["id"]]
    assert [i["id"] for i in store.list("bob")] == [other["id"]]
    assert store.list(None) == []

    store.snooze(item["id"], days=1)
    assert store.open_count("alice") == {"open": 1, "active": 0, "high": 0, "proposed": 0}
    clock.now += ua.DAY_S + 1
    assert store.open_count("alice")["active"] == 1                          # the snooze ended
    store.set_status(item["id"], DONE)
    assert store.list("alice") == [] and store.get(item["id"])["resolved_at"]
    store.set_status(item["id"], OPEN)
    assert store.get(item["id"])["resolved_at"] is None
    store.set_status(item["id"], DISMISSED)
    assert store.list("alice", DISMISSED)[0]["id"] == item["id"]
    with pytest.raises(ValueError):
        store.create("alice", "", command="")
    with pytest.raises(ValueError):
        store.create("alice", "Call the bank", due="next tuesday")


def test_proposed_item_becomes_open_when_asked_again(tmp_path):
    store = UserActionStore(tmp_path / "ua.json")
    proposed, _ = store.create("u", "x", command="sudo reboot", status=PROPOSED)
    item, created = store.create("u", "Reboot", command="sudo reboot", status=OPEN)
    assert not created and item["id"] == proposed["id"] and item["status"] == OPEN


def test_due_reminders_at_most_once_a_day(services):
    clock = Clock()
    store = UserActionStore(services.settings.paths.data_dir / "ua.json", clock=clock)
    services.user_actions = store
    sent = []
    services.scheduler = SimpleNamespace(tasks=SimpleNamespace(notify=lambda *args: sent.append(args)))
    yesterday = time.strftime("%Y-%m-%d", time.localtime(clock.now - ua.DAY_S))
    item, _ = store.create(None, "Renew the certificate", due=yesterday, why="it expires")
    store.create(None, "No due date")
    future, _ = store.create(None, "Later", due="2999-01-01")
    assert asyncio.run(ua.send_due_reminders(services, now=clock.now)) == 1
    assert sent[0][0] is None and "Renew the certificate" in str(sent[0][1])
    assert asyncio.run(ua.send_due_reminders(services, now=clock.now + 3600)) == 0      # not twice the same day
    clock.now += ua.DAY_S + 60
    store.snooze(item["id"], days=1)
    assert asyncio.run(ua.send_due_reminders(services, now=clock.now)) == 0             # snoozed
    clock.now += ua.DAY_S + 60
    assert asyncio.run(ua.send_due_reminders(services, now=clock.now)) == 1             # the next day again
    assert len(sent) == 2 and future["id"] not in str(sent)


def test_turn_note_first_turn_once_a_day_and_on_request(services):
    store = ua.user_action_store(services)
    high, _ = store.create(None, "Apply the tuning", command="sudo scripts/install/ollama_tuning.sh", priority="high", why="2x context")
    store.create(None, "Low thing", priority="low")
    note = ua.turn_note(services, None, "ciao", first_turn=True)
    assert ua.NOTE_TITLE in note and "Apply the tuning" in note and "Low thing" not in note
    assert "only if they are relevant" in note
    assert ua.turn_note(services, None, "ciao", first_turn=True) == ""        # mentioned today already
    assert ua.turn_note(services, None, "ciao", first_turn=False) == ""
    asked = ua.turn_note(services, None, "cosa mi resta da fare?", first_turn=False)
    assert "Apply the tuning" in asked and "Low thing" in asked and "asked what is left" in asked
    assert ua.turn_note(services, "someone-else", "what's left?", first_turn=False).endswith("nothing is waiting for them.")
    store.set_status(high["id"], DONE)
    assert "Apply the tuning" not in ua.turn_note(services, None, "what's left?", first_turn=False)


# --------------------------------------------------------------------------- #
# Auto-detection of done items
# --------------------------------------------------------------------------- #

def test_detects_done_by_ollama_tuning_and_path(services, tmp_path, monkeypatch):
    from engine.llm.residency import ollama_tuning

    store = ua.user_action_store(services)
    tuning, _ = store.create(None, "Tuning", command="sudo scripts/install/ollama_tuning.sh")
    program, _ = store.create(None, "Install fakeprog", command="sudo apt install fakeprog-carlegid")

    async def not_tuned(*args, **kwargs):
        return {"status": "not_tuned"}

    monkeypatch.setattr(ollama_tuning, "check", not_tuned)
    monkeypatch.setattr(ollama_tuning, "_cache", None)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    shown = {i["id"]: i for i in asyncio.run(ua.with_detection(services, store.list(None)))}
    assert not shown[tuning["id"]]["detected_done"] and not shown[program["id"]]["detected_done"]

    async def tuned(*args, **kwargs):
        return {"status": "tuned"}

    monkeypatch.setattr(ollama_tuning, "check", tuned)
    monkeypatch.setattr(ollama_tuning, "_cache", (time.monotonic(), {"status": "tuned"}))
    (tmp_path / "bin").mkdir()
    binary = tmp_path / "bin" / "fakeprog-carlegid"
    binary.write_text("#!/bin/sh\n", encoding="utf-8")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    shown = {i["id"]: i for i in asyncio.run(ua.with_detection(services, store.list(None)))}
    assert shown[tuning["id"]]["detected_done"] and shown[tuning["id"]]["detection_key"]
    assert shown[program["id"]]["detected_done"]
    assert store.get(tuning["id"])["status"] == OPEN                         # only PROPOSED: the user confirms
    # network users: no checks of the host computer
    hidden = asyncio.run(ua.with_detection(services, store.list(None), restricted=True))
    assert not any(i.get("detected_done") for i in hidden)
    # the note of the turn tells the model to ask for confirmation
    assert "ask the user to confirm" in ua.turn_note(services, None, "what's left?", first_turn=False)


# --------------------------------------------------------------------------- #
# Seed migration
# --------------------------------------------------------------------------- #

def test_seed_once_only_when_empty(services, tmp_path):
    snap = tmp_path / "vlc"
    snap.mkdir()
    assert ua.seed_owner_actions(services, vlc_snap=snap) == 2
    items = ua.user_action_store(services).list(None)
    commands = "\n".join(i["command"] for i in items)
    assert "ollama_tuning.sh' --dry-run" in commands or "ollama_tuning.sh --dry-run" in commands
    assert "sudo snap install kf6-core24 && sudo snap connect vlc:kf6-core24 kf6-core24" in commands
    assert all(i["priority"] == "high" and i["title_key"] for i in items)
    tuning = next(i for i in items if "ollama_tuning" in i["command"])
    assert tuning["check"] == {"kind": "ollama_tuning"} and "flash attention" in tuning["details"]
    assert ua.seed_owner_actions(services, vlc_snap=snap) == 0               # idempotent
    for item in items:
        ua.user_action_store(services).set_status(item["id"], DONE)
    assert ua.seed_owner_actions(services, vlc_snap=snap) == 0               # one-time: not back after done


def test_seed_skipped_when_the_list_is_not_empty(services, tmp_path):
    ua.user_action_store(services).create(None, "Something already there")
    assert ua.seed_owner_actions(services, vlc_snap=tmp_path / "missing") == 0
    assert len(ua.user_action_store(services).list(None)) == 1


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

def test_tools_add_list_close_and_isolation(services):
    from engine.tools.personal.user_actions import AddUserActionTool, ListUserActionsTool

    add, listing = AddUserActionTool(), ListUserActionsTool()
    result = asyncio.run(add.run({"title": "Install the VLC runtime", "command": SUDO_COMMAND, "why": "VLC does not start",
                                  "priority": "high", "due": "2999-01-01"}, context(services, "alice")))
    assert result.ok and result.cards and result.cards[0]["kind"] == ua.CARD_KIND
    item_id = result.cards[0]["action_id"]
    again = asyncio.run(add.run({"title": "same", "command": SUDO_COMMAND, "why": "x"}, context(services, "alice")))
    assert "Already in" in again.output
    bad = asyncio.run(add.run({"title": "x", "why": "y", "due": "soon"}, context(services, "alice")))
    assert not bad.ok

    mine = asyncio.run(listing.run({}, context(services, "alice")))
    assert "Install the VLC runtime" in mine.output and item_id in mine.output
    theirs = asyncio.run(listing.run({}, context(services, "bob")))
    assert "Install the VLC runtime" not in theirs.output
    stolen = asyncio.run(listing.run({"id": item_id, "status": "done"}, context(services, "bob")))
    assert not stolen.ok and ua.user_action_store(services).get(item_id)["status"] == OPEN
    closed = asyncio.run(listing.run({"id": item_id, "status": "done"}, context(services, "alice")))
    assert closed.ok and ua.user_action_store(services).get(item_id)["status"] == DONE


def test_tools_are_registered_with_policies():
    from engine.core.settings import get_settings
    from engine.tools.framework.registry import default_tools

    names = {tool.name for tool in default_tools()}
    assert {"add_user_action", "list_user_actions"} <= names
    policies = get_settings().agent.permissions
    assert policies["add_user_action"] == "auto" and policies["list_user_actions"] == "auto"


# --------------------------------------------------------------------------- #
# Post-turn: proposals vs direct creation
# --------------------------------------------------------------------------- #

def _chat(services, *pairs):
    conversation_id = services.conversations.create_conversation()["id"]
    for role, text in pairs:
        services.conversations.add_message(conversation_id, role, text)
    return conversation_id


def test_after_turn_proposes_and_remind_creates_directly(services):
    events = []

    async def emit(event):
        events.append(event)

    cid = _chat(services, ("user", "VLC non parte"), ("assistant", SUDO_ANSWER_IT))
    made = asyncio.run(ua.after_turn(services, cid, None, "VLC non parte", SUDO_ANSWER_IT, emit))
    assert len(made) == 1 and made[0]["status"] == PROPOSED and made[0]["priority"] == "high"
    stored = services.conversations.list_messages(cid)[-1]["attachments"]
    assert stored[-1]["kind"] == ua.CARD_KIND and stored[-1]["action_id"] == made[0]["id"]
    assert len(events) == 1
    # an ordinary answer: nothing
    assert asyncio.run(ua.after_turn(services, cid, None, "grazie", "Prego!", emit)) == []
    # dismissed: never proposed again
    ua.user_action_store(services).set_status(made[0]["id"], DISMISSED)
    assert asyncio.run(ua.after_turn(services, cid, None, "VLC?", SUDO_ANSWER_IT, emit)) == []

    # "ricordamelo" after the answer: the item of the PREVIOUS answer is created directly (open)
    other = "Devi eseguire questo comando:\n```bash\nsudo apt install ffmpeg\n```"
    cid2 = _chat(services, ("user", "mi serve ffmpeg"), ("assistant", other), ("user", "ok, ricordamelo"),
                 ("assistant", "Certo, l'ho segnato."))
    direct = asyncio.run(ua.after_turn(services, cid2, None, "ok, ricordamelo", "Certo, l'ho segnato.", emit))
    assert len(direct) == 1 and direct[0]["status"] == OPEN and direct[0]["origin"] == "user_request"
    # the model already recorded it with the tool: no proposal on top
    cid3 = _chat(services, ("user", "q"), ("assistant", "Lancia:\n```bash\nsudo apt install gimp\n```"))
    assert asyncio.run(ua.after_turn(services, cid3, None, "q", "Lancia:\n```bash\nsudo apt install gimp\n```", emit,
                                     tool_names=["add_user_action"])) == []
    # detection off: no proposals (an explicit request still works)
    services.settings.memory.user_action_detection = "off"
    cid4 = _chat(services, ("user", "q"), ("assistant", "Lancia:\n```bash\nsudo apt install krita\n```"))
    assert asyncio.run(ua.after_turn(services, cid4, None, "q", "Lancia:\n```bash\nsudo apt install krita\n```", emit)) == []
    # unquoted `off` in settings.yaml arrives as False: still off (M30)
    services.settings.memory.user_action_detection = False
    cid5 = _chat(services, ("user", "q"), ("assistant", "Lancia:\n```bash\nsudo apt install inkscape\n```"))
    assert asyncio.run(ua.after_turn(services, cid5, None, "q", "Lancia:\n```bash\nsudo apt install inkscape\n```", emit)) == []


# --------------------------------------------------------------------------- #
# Routes
# --------------------------------------------------------------------------- #

def test_routes_lifecycle_and_isolation(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("127.0.0.1", 50000)) as client:
        token = client.post("/api/auth/register", json={"username": "mario", "password": "segreta123-test-passphrase"}).json()["token"]
        mario = {"Authorization": f"Bearer {token}"}
        created = client.post("/api/user-actions", json={"title": "Sign the form", "priority": "high"}, headers=mario)
        assert created.status_code == 200, created.text
        item = created.json()
        assert "user_id" not in item and item["status"] == OPEN
        assert client.get("/api/user-actions/summary", headers=mario).json()["high"] == 1
        # the guest (owner at the computer) does not see mario's items (the guest has the one-time seed instead)
        assert item["id"] not in [i["id"] for i in client.get("/api/user-actions").json()]
        assert client.get(f"/api/user-actions/{item['id']}").status_code == 404
        assert client.post(f"/api/user-actions/{item['id']}/done").status_code == 404
        snoozed = client.post(f"/api/user-actions/{item['id']}/snooze", json={"days": 1}, headers=mario).json()
        assert snoozed["snoozed"] and client.get("/api/user-actions/summary", headers=mario).json()["active"] == 0
        edited = client.patch(f"/api/user-actions/{item['id']}", json={"due": "2999-12-31"}, headers=mario).json()
        assert edited["due"] == "2999-12-31"
        assert client.patch(f"/api/user-actions/{item['id']}", json={"due": "later"}, headers=mario).status_code == 400
        assert client.post(f"/api/user-actions/{item['id']}/done", headers=mario).json()["status"] == DONE
        assert client.get("/api/user-actions?status=done", headers=mario).json()[0]["id"] == item["id"]
        assert client.post(f"/api/user-actions/{item['id']}/reopen", headers=mario).json()["status"] == OPEN
        assert client.post(f"/api/user-actions/{item['id']}/dismiss", headers=mario).json()["status"] == DISMISSED
        assert client.get("/api/user-actions?status=bogus", headers=mario).status_code == 400
        # a proposal: Add
        store = ua.user_action_store(client.app.state.services)
        user_id = client.get("/api/auth/me", headers=mario).json()["user"]["id"]
        proposal, _ = store.create(user_id, "x", command="sudo reboot", status=PROPOSED)
        assert client.post(f"/api/user-actions/{proposal['id']}/accept", headers=mario).json()["status"] == OPEN


# --------------------------------------------------------------------------- #
# MULTI-TURN through the real chat runner
# --------------------------------------------------------------------------- #

MODEL = "ua-test"
MAIN_SYSTEM_START = ("You are CarlEgid, a personal assistant", "You are CarlEgid, an autonomous coding AGENT")   # chat / coding


class FakeModel:
    def __init__(self):
        self.script: list[dict] = []
        self.requests: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        main = str(messages[0].get("content") or "").startswith(MAIN_SYSTEM_START)
        if main:
            self.requests.append(json.loads(json.dumps(messages)))
        chunk = self.script.pop(0) if main and self.script else {"message": {"content": "Ok."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def offline_runner(services):
    from engine.agents.chat.runner import ChatRunner
    from engine.llm.catalogue.model_registry import ModelInfo

    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384)
    fake = FakeModel()

    async def get_model(name):
        return model if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return [services.tools.get("add_user_action"), services.tools.get("list_user_actions")]

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    return ChatRunner(services), fake


async def drain(stream, timeout: float = 60.0):
    async def collect():
        return [json.loads(sse[6:]) async for sse in stream]
    return await asyncio.wait_for(collect(), timeout)


def text_chunk(content):
    return {"message": {"content": content}, "done": True}


def tool_chunk(name, arguments):
    return {"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}, "done": True}


def test_multi_turn_proposal_then_new_chat_sees_the_open_item(services):
    from engine.agents.chat.runner import ChatTurnRequest

    runner, fake = offline_runner(services)
    store = ua.user_action_store(services)

    def request(conversation_id, text):
        return ChatTurnRequest(conversation_id=conversation_id, message=text, model=MODEL, language="it")

    async def scenario():
        # Turn 1: the answer hands a sudo command over to the user -> "Add to your to-do list?" card
        fake.script = [text_chunk(SUDO_ANSWER_IT)]
        first = await drain(runner.stream_turn(request(None, "Perché VLC non parte?")))
        cid = next(e["conversation"]["id"] for e in first if e["type"] == "conversation")
        # Turn 2 in the same chat: the card is in the history, the turn works (no 'path' crash)
        fake.script = [text_chunk("Prego!")]
        second = await drain(runner.stream_turn(request(cid, "Grazie, lo farò dopo")))
        return cid, first, second

    cid, first, second = asyncio.run(scenario())
    for events in (first, second):
        assert not [e for e in events if e["type"] == "error"], events
        assert events[-1]["type"] == "done"
    cards = [e["file"] for e in first if e["type"] == "attachment" and e["file"].get("kind") == ua.CARD_KIND]
    assert len(cards) == 1
    proposal = store.get(cards[0]["action_id"])
    assert proposal["status"] == PROPOSED and proposal["command"] == SUDO_COMMAND and proposal["conversation_id"] == cid
    answer = [m for m in services.conversations.list_messages(cid) if m["role"] == "assistant"][0]
    assert any(a.get("kind") == ua.CARD_KIND for a in answer["attachments"])
    assert not [e for e in second if e["type"] == "attachment" and e["file"].get("kind") == ua.CARD_KIND]

    # The user clicks Add
    store.set_status(proposal["id"], OPEN)
    count = len(fake.requests)

    async def new_chat():
        # New chat, first turn: "what's left?" -> the model also reads the list with the tool, then answers
        fake.script = [tool_chunk("list_user_actions", {}), text_chunk("Ti resta da installare kf6-core24.")]
        return await drain(runner.stream_turn(request(None, "cosa mi resta da fare?")))

    third = asyncio.run(new_chat())
    assert not [e for e in third if e["type"] == "error"] and third[-1]["type"] == "done"
    steps = fake.requests[count:]
    assert len(steps) == 2
    note_messages = [m for m in steps[0] if ua.NOTE_TITLE in str(m.get("content") or "")]
    assert len(note_messages) == 1 and SUDO_COMMAND in note_messages[0]["content"]
    assert "asked what is left" in note_messages[0]["content"]
    # prefix-cache contract: the second step extends the first one byte for byte (the note is not edited)
    assert steps[1][:len(steps[0])] == steps[0]
    tool_outputs = [m for m in steps[1] if m.get("role") == "tool"]
    assert tool_outputs and SUDO_COMMAND in tool_outputs[-1]["content"]

    # A later ordinary turn of that new chat: no note any more (not the first turn, not asked)
    new_cid = next(e["conversation"]["id"] for e in third if e["type"] == "conversation")
    count = len(fake.requests)
    fake.script = [text_chunk("Ok.")]
    asyncio.run(drain(runner.stream_turn(request(new_cid, "Dimmi una curiosità sui gatti"))))
    latest_user = [m for m in fake.requests[-1] if m.get("role") == "user"][-1]
    assert ua.NOTE_TITLE not in str(latest_user.get("content"))
