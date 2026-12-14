"""
One Telegram topic per CarlEgid chat (integrations.telegram.topics, engine/integrations/channels/telegram_topics.py) and
getMe read in both shapes (telegram_api.bot_info, Bot API 10.5 BotFullInfo and the former User): topic mode turned on
when needed, a message in a topic continuing that topic's chat and answered there, a topic the owner created becoming a
new chat, /new and /continue N with topics (and /chats unchanged), agent tasks in their own topic, the mirror in the
chat's topic, a deleted topic and a failing creation falling back to today's behaviour (logged once, retried later,
measured with a fake clock), confidential chats never getting a topic, only the paired account in the private chat,
and the switch off identical to today. Everything against a fake Bot API: nothing reaches Telegram.
"""

from __future__ import annotations

import logging

from engine.integrations.channels.agent_tasks import TaskJob
from engine.integrations.channels.telegram_api import BotInfo, TopicAddress, bot_info, thread_of
from engine.integrations.channels.telegram_topics import RETRY_AFTER_S
from tests.support.telegram_fake import BOT, BotApi, in_topic, paired_bridge, run
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, STRANGER_TG, FakeRunner, _bridge, _update


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _texts(fake: BotApi) -> list[tuple[int | None, str]]:
    return [(body.get("message_thread_id"), body["text"]) for body in fake.of("sendMessage")]


# --------------------------------------------------------------------------- #
# getMe in both shapes (Bot API 10.5 moved fields from User to BotFullInfo)
# --------------------------------------------------------------------------- #

def test_get_me_is_read_in_the_bot_full_info_shape_and_in_the_former_user_shape(services):
    full = BotApi(full_info=True, topics_enabled=True, sidebar=True).me()
    user = BotApi(full_info=False, topics_enabled=True).me()
    assert "username" not in full and bot_info(full) == BotInfo(BOT, True, True, True)
    assert bot_info(user) == BotInfo(BOT, True, True, False)               # no sidebar field before 10.5
    assert bot_info(None) == BotInfo() and bot_info({"username": "x", "has_topics_enabled": "yes"}).topics_enabled is False
    fake = BotApi(full_info=True)

    async def scenario():
        bridge = _bridge(services, fake)
        await bridge.set_token("123456:" + "A" * 35)
        return bridge.load_state().bot_username

    assert run(scenario()) == BOT                                          # from active_usernames


def test_a_topic_address_is_the_chat_id_everywhere_it_is_compared():
    address = TopicAddress(OWNER_CHAT, 501)
    assert address == OWNER_CHAT and hash(address) == hash(OWNER_CHAT) and str(address) == str(OWNER_CHAT)
    assert thread_of(address) == 501 and thread_of(OWNER_CHAT) is None and {address: 1}[OWNER_CHAT] == 1


# --------------------------------------------------------------------------- #
# Topics: the conversation
# --------------------------------------------------------------------------- #

def test_new_opens_a_topic_and_a_message_there_continues_its_chat_answered_in_it(services):
    fake, runner = BotApi(full_info=False, topics_enabled=False), FakeRunner()

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, topics=True)
        await bridge.process_update(_update(2, OWNER_TG, "/new"))
        new_chat = bridge.load_state().conversation_id
        await bridge.process_update(in_topic(3, OWNER_TG, "sum", 501))
        return bridge, new_chat

    bridge, new_chat = run(scenario())
    assert fake.of("setMySettings") == [{"has_topics_enabled": True, "has_topic_sidebar": True}]
    assert fake.of("createForumTopic")[0]["chat_id"] == OWNER_CHAT
    assert _texts(fake)[0] == (501, "New chat started.")
    assert runner.requests[-1].conversation_id == new_chat                 # the topic's chat, continued
    assert _texts(fake)[-1][0] == 501                                      # answered in the topic
    assert all(body.get("message_thread_id") == 501 for body in fake.of("sendChatAction"))
    assert bridge.load_state().topics[new_chat]["thread"] == 501


def test_a_topic_the_owner_created_becomes_a_chat_named_after_it_and_general_stays_as_today(services):
    fake, runner = BotApi(topics_enabled=True, sidebar=True), FakeRunner()

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, topics=True)
        before = bridge.load_state().conversation_id
        created = _update(2, OWNER_TG, None, forum_topic_created={"name": "Holiday plan", "icon_color": 7322096})
        created["message"].update({"message_thread_id": 777, "is_topic_message": True})
        await bridge.process_update(created)                               # a service message: never a turn
        assert runner.requests == [] and fake.of("sendMessage") == []
        await bridge.process_update(in_topic(3, OWNER_TG, "where shall we go?", 777))
        holiday = runner.requests[-1].conversation_id
        await bridge.process_update(_update(4, OWNER_TG, "and outside a topic?"))
        return bridge, before, holiday

    bridge, before, holiday = run(scenario())
    assert holiday != before and services.conversations.get_conversation(holiday)["title"] == "Holiday plan"
    assert fake.of("setMySettings") == [] and fake.of("createForumTopic") == []   # topic mode already on
    assert _texts(fake)[0][0] == 777
    assert runner.requests[-1].conversation_id == holiday                  # the current chat, as today
    assert _texts(fake)[-1][0] is None                                     # answered where it was written


def test_renaming_follows_both_ways(services):
    fake = BotApi(topics_enabled=True, sidebar=True)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), topics=True)
        await bridge.process_update(_update(2, OWNER_TG, "/new"))
        chat = bridge.load_state().conversation_id
        services.conversations.update_conversation(chat, title="Rome trip")      # titled on the PC
        await bridge.process_update(in_topic(3, OWNER_TG, "hello", 501))
        renamed = _update(4, OWNER_TG, None, forum_topic_edited={"name": "Rome 2027"})
        renamed["message"].update({"message_thread_id": 501, "is_topic_message": True})
        await bridge.process_update(renamed)                               # renamed on the phone
        return chat

    chat = run(scenario())
    assert fake.of("editForumTopic") == [{"chat_id": OWNER_CHAT, "message_thread_id": 501, "name": "Rome trip"}]
    assert services.conversations.get_conversation(chat)["title"] == "Rome 2027"


def test_continue_n_opens_the_chat_in_its_topic_with_a_link_and_chats_is_unchanged(services):
    fake = BotApi(topics_enabled=True, sidebar=True)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), topics=True)
        for title in ("Budget", "Garden"):                                 # listed: chats with a message
            services.conversations.add_message(services.conversations.create_conversation(title=title)["id"], "user", "hi")
        await bridge.process_update(_update(2, OWNER_TG, "/chats"))
        listing = _texts(fake)[-1]
        number = next(line.split(".")[0] for line in listing[1].splitlines() if line.endswith("Budget"))
        await bridge.process_update(_update(3, OWNER_TG, f"/continue {number}"))
        await bridge.process_update(_update(4, OWNER_TG, "/continue 99"))
        return listing

    listing = run(scenario())
    assert listing[0] is None and "2. " in listing[1] and "Budget" in listing[1] and "Garden" in listing[1]
    assert fake.of("createForumTopic")[0]["name"] == "Budget"
    texts = _texts(fake)
    assert (501, "Now continuing: Budget") in texts
    assert (None, f"Now continuing: Budget\nIts topic: https://t.me/{BOT}/501") in texts
    assert texts[-1] == (None, "Send /chats, then /continue N with the number of the chat.")


def test_an_agent_task_runs_in_its_own_topic(services):
    fake = BotApi(topics_enabled=True, sidebar=True)
    runner = FakeRunner([{"type": "message_start"}, {"type": "token", "text": "Report: all green."}])

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, topics=True, tasks={"enabled": True})
        await bridge.process_update(_update(2, OWNER_TG, "/new"))
        inbound = bridge.inbound(_update(3, OWNER_TG, "@carlegid check the CI")["message"])
        await bridge.run_task(TaskJob(inbound, "check the CI"))
        return bridge

    bridge = run(scenario())
    state = bridge.load_state()
    task_thread = state.topics[state.task_conversation_id]["thread"]
    assert task_thread != state.topics[state.conversation_id]["thread"]   # never mixed with the conversation
    assert fake.of("createForumTopic")[-1]["name"] == "Tasks from Telegram"
    texts = _texts(fake)
    assert (None, f"The task runs in its own topic: https://t.me/{BOT}/{task_thread}") in texts
    assert any(thread == task_thread and text.startswith("🛠 Task started") for thread, text in texts)
    assert texts[-1] == (task_thread, "Report: all green\\.")


def test_the_mirror_of_a_pc_answer_goes_to_the_chat_topic(services):
    fake = BotApi(topics_enabled=True, sidebar=True)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), topics=True)
        chat = services.conversations.create_conversation(title="Notes")["id"]
        services.conversations.add_message(chat, "user", "What is 2+2?")
        services.conversations.add_message(chat, "assistant", "4")
        bridge.bind_conversation(chat, mirror=True)
        return await bridge.mirror_turn(chat)

    assert run(scenario()) is True
    assert {thread for thread, _ in _texts(fake)} == {501}


def test_the_live_replica_of_a_pc_turn_goes_to_the_chat_topic(services):
    import asyncio
    from types import SimpleNamespace

    fake = BotApi(topics_enabled=True, sidebar=True)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), topics=True)
        chat = services.conversations.create_conversation(title="Plans")["id"]
        services.conversations.add_message(chat, "user", "Plan the week")
        services.conversations.add_message(chat, "assistant", "Monday: rest.")
        events: asyncio.Queue = asyncio.Queue()
        events.put_nowait(None)                                            # the turn already ended
        await bridge.replicate_turn(chat, SimpleNamespace(message="Plan the week", language=None), events)
        return bridge.load_state().topics[chat]["thread"]

    thread = run(scenario())
    assert {t for t, _ in _texts(fake)} == {thread} and _texts(fake)[-1][1] == "Monday: rest\\."


def test_a_confidential_chat_never_gets_a_topic(services):
    fake = BotApi(topics_enabled=True, sidebar=True)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), topics=True)
        bridge._confidential = lambda conversation_id: True
        state = bridge.load_state()
        chat = services.conversations.create_conversation(title="Divorce lawyer")["id"]
        return await bridge.conversation_place(state, chat, state.chat_id)

    place = run(scenario())
    assert thread_of(place) is None and place == OWNER_CHAT and fake.of("createForumTopic") == []


# --------------------------------------------------------------------------- #
# Fallbacks
# --------------------------------------------------------------------------- #

def test_a_deleted_topic_costs_no_message_and_the_chat_gets_a_new_topic(services):
    fake = BotApi(topics_enabled=True, sidebar=True)

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), topics=True)
        await bridge.process_update(_update(2, OWNER_TG, "/new"))
        chat = bridge.load_state().conversation_id
        fake.deleted.add(501)                                              # the owner deleted the topic
        state = bridge.load_state()
        await bridge.send_answer(await bridge.conversation_place(state, chat, state.chat_id), "still **here**")
        forgotten = chat not in bridge.load_state().topics
        state = bridge.load_state()
        place = await bridge.conversation_place(state, chat, state.chat_id)
        return forgotten, place

    forgotten, place = run(scenario())
    assert forgotten and thread_of(place) == 502                           # a new topic the next time
    assert [b.get("message_thread_id") for b in fake.of("sendMessage")] == [501, 501, None]
    assert fake.sent[-1]["text"] == "still *here*"                         # delivered, without a topic


def test_topic_creation_failing_falls_back_logs_once_and_retries_later(services, caplog):
    fake, clock = BotApi(topics_enabled=True, sidebar=True), Clock()
    fake.refuse["createForumTopic"] = (400, "Bad Request: not enough rights to create a topic")

    async def scenario():
        bridge = await paired_bridge(services, fake, FakeRunner(), topics=True)
        bridge.topics._clock = clock
        await bridge.process_update(_update(2, OWNER_TG, "/new"))
        await bridge.process_update(_update(3, OWNER_TG, "/new"))
        attempts = len(fake.of("createForumTopic"))
        clock.now += RETRY_AFTER_S + 1
        del fake.refuse["createForumTopic"]
        await bridge.process_update(_update(4, OWNER_TG, "/new"))
        return attempts

    with caplog.at_level(logging.DEBUG, logger="engine.integrations.channels.telegram_topics"):
        attempts = run(scenario())
    assert attempts == 1                                                   # not hammered while it fails
    assert _texts(fake) == [(None, "New chat started."), (None, "New chat started."), (501, "New chat started.")]
    assert len([r for r in caplog.records if r.levelno == logging.WARNING and r.name.endswith("telegram_topics")]) == 1


def test_topic_mode_refused_by_an_older_server_is_today_s_behaviour(services):
    fake = BotApi(full_info=False, topics_enabled=False)
    fake.refuse["setMySettings"] = (404, "Not Found: method not found")
    runner = FakeRunner()

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, topics=True)
        await bridge.process_update(_update(2, OWNER_TG, "/new"))
        await bridge.process_update(_update(3, OWNER_TG, "hi"))

    run(scenario())
    assert fake.of("createForumTopic") == [] and all(thread is None for thread, _ in _texts(fake))
    assert len(runner.requests) == 1


# --------------------------------------------------------------------------- #
# Security and the switch off
# --------------------------------------------------------------------------- #

def test_only_the_paired_account_in_its_private_chat_gets_topics(services):
    fake, runner = BotApi(topics_enabled=True, sidebar=True), FakeRunner()

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, topics=True)
        await bridge.process_update(in_topic(2, STRANGER_TG, "hello", 900))
        stranger = _update(3, STRANGER_TG, None, forum_topic_created={"name": "Owned"})
        stranger["message"].update({"message_thread_id": 901, "is_topic_message": True})
        await bridge.process_update(stranger)
        group = in_topic(4, OWNER_TG, "in a forum group", 902)
        group["message"]["chat"] = {"id": -100123, "type": "supergroup", "is_forum": True}
        return bridge, bridge.inbound(group["message"])

    bridge, group_inbound = run(scenario())
    assert runner.requests == [] and fake.calls == [] and bridge.topics._names == {}
    assert thread_of(group_inbound.address) is None                        # a group never gets topics


def test_switch_off_is_today_s_behaviour(services):
    fake, runner = BotApi(topics_enabled=True, sidebar=True), FakeRunner()

    async def scenario():
        bridge = await paired_bridge(services, fake, runner, topics=False)
        await bridge.process_update(in_topic(2, OWNER_TG, "sum", 501))
        await bridge.process_update(_update(3, OWNER_TG, "/new"))
        await bridge.process_update(_update(4, OWNER_TG, "/continue 1"))
        return bridge

    bridge = run(scenario())
    assert set(fake.methods()) <= {"sendMessage", "sendChatAction"}
    assert all("message_thread_id" not in body for _, body in fake.calls)
    assert fake.sent[0] == {"chat_id": OWNER_CHAT, "text": "*Done*: 3\\.5 \\+ 1 \\= 4\\.5\\!", "parse_mode": "MarkdownV2",
                            "link_preview_options": {"is_disabled": True}}
    assert _texts(fake)[1] == (None, "New chat started.") and bridge.load_state().topics == {}
