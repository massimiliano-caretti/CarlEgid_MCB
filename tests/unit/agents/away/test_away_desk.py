"""
The away desk (engine/agents/away/desk.py) and the permission manager's hold (security/permissions/away_hold.py):

  - entering and leaving is kept in data/away/away.json (the user's only) and comes back after a restart;
  - the interface's switch keeps the mode for the message that hands the work over, the next message brings him back;
  - a dialog of an away chat is held, never shown and never approved; full access and auto policies work as before,
    outward tools are held; a destructive confirmation is held too;
  - on the return card an allowed action is approved ONCE for exactly its call; a refused or undecided one never;
  - nobody away: request() is unchanged and nothing is written.
"""

from __future__ import annotations

import asyncio
import json
import stat

from engine.agents.away import desk as away_desk
from engine.security.permissions.away_hold import BATCH, HELD
from engine.security.permissions.permission_manager import DENIED, PermissionManager


def manager_and_desk(tmp_path, policies=None):
    permissions = PermissionManager(policies or {"read_file": "auto"})
    desk = away_desk.AwayDesk(tmp_path / "away" / "away.json", permissions.away)
    permissions.away.desk = desk
    return permissions, desk


def ask(permissions, conversation_id, tool, arguments, events, **options):
    async def emit(event):
        events.append(event)

    async def run():
        settled: dict = {}
        task = asyncio.create_task(permissions.request(conversation_id, tool, arguments, f"Run {tool}", emit,
                                                       report=settled, **options))
        await asyncio.sleep(0.01)
        for pending in permissions.waiting(conversation_id):   # a dialog shown: the test refuses it
            permissions.resolve(pending.request_id, "deny")
        return await task, settled
    return asyncio.run(run())


def test_the_mode_is_kept_on_disk_and_restored(tmp_path):
    permissions, desk = manager_and_desk(tmp_path)
    assert desk.enter("c1", "u1", away_desk.VIA_PHRASE) is True and desk.enter("c1", "u1", away_desk.VIA_PHRASE) is False
    path = tmp_path / "away" / "away.json"
    assert json.loads(path.read_text())["chats"]["c1"]["away"] is True
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    again = PermissionManager({})
    restored = away_desk.AwayDesk(path, again.away)
    assert restored.is_away("c1") and again.away.of("c1")
    assert desk.leave("c1") is True and not permissions.away.of("c1") and desk.leave("c1") is False


def test_the_switch_keeps_the_mode_for_the_message_that_hands_the_work_over(tmp_path):
    _, desk = manager_and_desk(tmp_path)
    desk.enter("c1", None, away_desk.VIA_TOGGLE)
    assert desk.hand_over("c1") is True            # the task he writes before leaving
    assert desk.hand_over("c1") is False           # the next message: he is back
    desk.enter("c2", None, away_desk.VIA_PHRASE)
    assert desk.hand_over("c2") is False           # the phrase was the hand-over itself


def test_an_away_chats_dialog_is_held_never_shown_nor_approved(tmp_path):
    permissions, desk = manager_and_desk(tmp_path)
    desk.enter("c1", None, away_desk.VIA_PHRASE)
    events: list = []
    allowed, settled = ask(permissions, "c1", "deploy", {"target": "prod", "token": "x" * 2000}, events)
    assert allowed is False and settled["by"] == HELD and events == []
    items = desk.state("c1")["items"]
    assert len(items) == 1 and items[0]["kind"] == "permission" and items[0]["tool"] == "deploy"
    assert len(items[0]["arguments"]["token"]) < 700                  # the card shows a short value
    ask(permissions, "c1", "deploy", {"target": "prod", "token": "x" * 2000}, events)
    assert len(desk.state("c1")["items"]) == 1                        # the same call twice: held once
    allowed, settled = ask(permissions, "c1", "read_file", {"path": "a"}, events)
    assert allowed is True and settled["by"] == "chat_grant"          # an auto tool runs as usual
    # another chat is not away: its dialog is shown (and refused by the test here)
    allowed, settled = ask(permissions, "c2", "deploy", {"target": "prod"}, events)
    assert allowed is False and settled["by"] == "user" and [e.type for e in events] == ["permission_request",
                                                                                          "permission_resolved"]


def test_full_access_still_approves_what_it_did_and_outward_actions_are_held(tmp_path):
    permissions, desk = manager_and_desk(tmp_path)
    desk.enter("c1", None, away_desk.VIA_PHRASE)
    permissions.set_full_access("c1", True)
    events: list = []
    assert ask(permissions, "c1", "write_file", {"path": "a"}, events)[0] is True
    allowed, settled = ask(permissions, "c1", "send_email", {"to": "x@example.org"}, events)
    assert allowed is False and settled["by"] == HELD and events == []


def test_a_destructive_confirmation_is_held(tmp_path):
    permissions, desk = manager_and_desk(tmp_path)
    desk.enter("c1", None, away_desk.VIA_PHRASE)
    events: list = []

    async def emit(event):
        events.append(event)
    outcome = asyncio.run(permissions.confirm_destructive("c1", "run_shell", {"command": "rm -rf build"},
                                                          "Delete build", {"warning": "1 folder"}, emit))
    assert outcome == DENIED and events == []
    assert desk.state("c1")["items"][0]["kind"] == "destructive"


def test_the_return_card_approves_an_allowed_call_once_and_nothing_else(tmp_path):
    permissions, desk = manager_and_desk(tmp_path)
    desk.enter("c1", None, away_desk.VIA_PHRASE)
    events: list = []
    for target in ("prod", "staging", "qa"):
        ask(permissions, "c1", "deploy", {"target": target}, events)
    desk.hold_question("c1", {"question": "Which database?", "options": [{"label": "Postgres"}, {"label": "SQLite"}],
                              "recommended": 0}, why="the schema depends on it", blocks="the migration")
    items = {item.get("arguments", {}).get("target", "q"): item["id"] for item in desk.state("c1")["items"]}
    result = desk.settle("c1", {items["q"]: "SQLite"}, {items["prod"]: True, items["staging"]: False})
    assert result["approved"] == 1 and result["cleared"] == 4
    assert result["message"].splitlines() == ["Which database? → SQLite", "✓ Run deploy", "✗ Run deploy"]
    assert not permissions.away.of("c1") and desk.state("c1")["items"] == []
    allowed, settled = ask(permissions, "c1", "deploy", {"target": "prod"}, events)
    assert allowed is True and settled["by"] == BATCH and events == []       # the allowed call, without a dialog
    allowed, settled = ask(permissions, "c1", "deploy", {"target": "prod"}, events)
    assert settled["by"] == "user"                                           # once only: then the dialog again
    assert ask(permissions, "c1", "deploy", {"target": "staging"}, [])[1]["by"] == "user"   # refused: the dialog
    assert ask(permissions, "c1", "deploy", {"target": "qa"}, [])[1]["by"] == "user"        # undecided: the dialog
    assert desk.take_return("c1") is True and desk.take_return("c1") is False


def test_discarding_sends_nothing_and_approves_nothing(tmp_path):
    permissions, desk = manager_and_desk(tmp_path)
    desk.enter("c1", None, away_desk.VIA_PHRASE)
    ask(permissions, "c1", "deploy", {"target": "prod"}, [])
    item = desk.state("c1")["items"][0]["id"]
    assert desk.settle("c1", {}, {item: True}, discard=True) == {"message": "", "approved": 0, "cleared": 1}
    assert ask(permissions, "c1", "deploy", {"target": "prod"}, [])[1]["by"] == "user"


def test_nobody_away_costs_nothing_and_writes_nothing(tmp_path):
    permissions = PermissionManager({})
    assert permissions.away.busy is False and permissions.away.desk is None
    events: list = []
    allowed, settled = ask(permissions, "c1", "deploy", {"target": "prod"}, events)
    assert settled["by"] == "user" and not (tmp_path / "away").exists()


def test_the_users_messages_switch_the_mode_and_the_engines_own_turns_do_not(tmp_path):
    from types import SimpleNamespace

    from engine.agents.away import turn as away_turn

    services = SimpleNamespace(permissions=PermissionManager({}),
                               settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)))
    request = SimpleNamespace(user_id="u1", autonomous=False, channel=None, fixed_tools=None, background_task=None,
                              chat_message=None, callback=None, resume=False, temporary=False)
    assert away_turn.begin(services, request, "c1", "Correggi il bug in parse.py") is False
    assert services.permissions.away.desk is None                       # nobody away: no desk, no file
    assert away_turn.begin(services, request, "c1", "vado via, procedi") is True
    woken = SimpleNamespace(**{**vars(request), "background_task": {"id": "t1"}})
    assert away_turn.begin(services, woken, "c1", "Background task finished") is True   # not the user: still away
    assert away_turn.user_wrote(services, "c1", "u1", "eccomi, a che punto sei?") is False   # an interjection: back
    assert not services.permissions.away.of("c1")
    assert away_turn.user_wrote(services, "c1", "u1", "I'm away, go on") is True   # said while a turn works
    assert away_turn.loop_notes(services, "c1", True) == [away_turn.TURN_NOTE]
    temporary = SimpleNamespace(**{**vars(request), "temporary": True})
    assert away_turn.begin(services, temporary, "c2", "vado via, procedi") is False   # a temporary chat keeps nothing
