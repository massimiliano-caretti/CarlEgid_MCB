"""
CHS-2 (the owner, 2026-11-25: the status said the person was working while CarlEgid was selected): the texts the
engine sends naming who answers follow the chat's side: CarlEgid in CarlEgid.SYSTEM's chats, the person's name in
hers (a man's too): the channel's "is working" board, the AI notice, a phone message's prefix.
"""

from __future__ import annotations

from engine.agents.chat import interlocutors
from engine.core import persons
from engine.integrations.channels.task_report import TaskProgress
from engine.security.auth import ai_disclosure
from engine.storage import space_ids
from engine.storage.chat_spaces import chat_space
from tests.support.chat_spaces_fixture import MAIN_FIRST, spaced_services, spaced_settings  # noqa: F401


def _chats(services):
    with chat_space(space_ids.system_space(None)):
        system = services.conversations.create_conversation(title="code")["id"]
        services.conversations.add_message(system, "assistant", "done")
    hers = services.conversations.create_conversation(title="talk")["id"]
    services.conversations.add_message(hers, "assistant", "hello")
    return system, hers


def test_the_answerer_is_named_by_the_chats_side(spaced_services):
    system, hers = _chats(spaced_services)
    assert interlocutors.answerer_name(spaced_services, system) == "CarlEgid"
    assert interlocutors.answerer_name(spaced_services, hers) == MAIN_FIRST
    with chat_space(space_ids.system_space(None)):                      # no chat: the turn's own space
        assert interlocutors.answerer_name(spaced_services) == "CarlEgid"
    assert interlocutors.answerer_name(spaced_services) == MAIN_FIRST


def test_a_mans_chat_is_named_by_his_name(spaced_services):
    data_dir = spaced_services.settings.paths.data_dir
    persons.create(data_dir, persons.Person(id="second-id", role="main", first_name="Leo", last_name="Sample",
                                            born="2026-03-03", gender="masculine", owner="someone"), "someone_00000001")
    persons.configure(data_dir, bind=False)
    with chat_space(space_ids.person_space("second-id")):
        his = spaced_services.conversations.create_conversation(title="his")["id"]
    assert interlocutors.answerer_name(spaced_services, his) == "Leo"


def test_the_channel_board_and_the_ai_notice_follow_the_side(spaced_services):
    system, hers = _chats(spaced_services)
    board = TaskProgress(None, None, 60, answerer=interlocutors.answerer_name(spaced_services, system))._board()
    assert "CarlEgid" in board and MAIN_FIRST not in board
    assert MAIN_FIRST in TaskProgress(None, None, 60, answerer=MAIN_FIRST)._board()
    spaced_services.settings.server.network_ai_disclosure = True
    his_notice = ai_disclosure.channel_answer(spaced_services, system, "ok", owner=False, language="en")
    her_notice = ai_disclosure.channel_answer(spaced_services, hers, "ok", owner=False, language="en")
    assert his_notice.startswith("You are talking to CarlEgid, an AI system: its answers")
    assert her_notice.startswith(f"You are talking to {MAIN_FIRST} in CarlEgid, an AI system: its answers")


def test_a_phone_message_from_carlegids_chat_starts_with_his_name(spaced_services):
    from engine.tools.personal.phone_message import prefix

    assert prefix() == f"{MAIN_FIRST}: "
    with chat_space(space_ids.system_space(None)):
        assert prefix() == "CarlEgid: "
