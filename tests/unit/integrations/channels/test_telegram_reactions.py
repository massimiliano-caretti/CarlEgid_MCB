"""
Reactions as feedback on Telegram (integrations.telegram.reactions_feedback, telegram_reactions.py): message_reaction
asked in allowed_updates only with the switch on; a 👍 / 👎 by the paired user in the paired private chat on a message
an answer was sent in is the PC's thumbs up / down (taken back when the reaction goes), with no message back; other
emoji, other people, other chats and other messages change nothing; a comment written on the PC is kept; the switch
off identical to today. A fake Bot API: nothing reaches Telegram.
"""

from __future__ import annotations

from engine.integrations.channels.telegram_reactions import MAX_REMEMBERED, rating_of
from tests.support.telegram_fake import BotApi, paired_bridge, run
from tests.unit.integrations.test_sharing_bridge_batch import OWNER_CHAT, OWNER_TG, STRANGER_TG, _update


class StoringRunner:
    """A runner that writes its answer into the chat, as the real one does."""

    def __init__(self, services, text="Sow the beans in April, after the last frost."):
        self.services, self.text, self.requests = services, text, []

    def validate(self, request):
        pass

    async def stream_turn(self, request):
        import json

        self.requests.append(request)
        self.services.conversations.add_message(request.conversation_id, "user", request.message)
        self.services.conversations.add_message(request.conversation_id, "assistant", self.text)
        for event in ({"type": "message_start"}, {"type": "token", "text": self.text}):
            yield f"data: {json.dumps(event)}\n\n"
        yield 'data: {"type": "done"}\n\n'


def _reaction(message_id: int, old: list[str], new: list[str], user: int = OWNER_TG, chat: int = OWNER_CHAT,
              kind: str = "private", update_id: int = 80) -> dict:
    return {"update_id": update_id, "message_reaction": {
        "chat": {"id": chat, "type": kind}, "message_id": message_id, "user": {"id": user, "is_bot": False},
        "date": 1765700000, "old_reaction": [{"type": "emoji", "emoji": e} for e in old],
        "new_reaction": [{"type": "emoji", "emoji": e} for e in new]}}


def _feedback(services, message_id: str) -> tuple:
    row = services.database.query("SELECT feedback, feedback_comment FROM messages WHERE id = ?", (message_id,))[0]
    return row["feedback"], row["feedback_comment"]


def _answered(services, fake, **switches):
    async def scenario():
        bridge = await paired_bridge(services, fake, StoringRunner(services), reactions_feedback=True, **switches)
        await bridge.process_update(_update(2, OWNER_TG, "when do I sow the beans?"))
        return bridge

    bridge = run(scenario())
    chat = bridge.load_state().conversation_id
    answer = [m for m in services.conversations.list_messages(chat) if m["role"] == "assistant"][-1]
    (telegram_id, rated), = bridge.load_state().answers.items()          # the message the answer was sent in
    assert rated == answer["id"] and int(telegram_id) == len(fake.sent)  # the fake's message_id counts its messages
    return bridge, answer["id"], int(telegram_id)


def test_rating_of_reads_a_reaction_change():
    assert rating_of([], [{"type": "emoji", "emoji": "👍"}]) == (True, "up")
    assert rating_of([{"type": "emoji", "emoji": "👍"}], [{"type": "emoji", "emoji": "👎"}]) == (True, "down")
    assert rating_of([{"type": "emoji", "emoji": "👎"}], []) == (True, None)
    assert rating_of([], [{"type": "emoji", "emoji": "🔥"}]) == (False, None)
    assert rating_of([], [{"type": "custom_emoji", "custom_emoji_id": "1"}]) == (False, None)
    assert rating_of(None, None) == (False, None)


def test_a_thumbs_reaction_is_the_pcs_thumbs_with_no_message_back(services):
    fake = BotApi()
    bridge, answer_id, telegram_id = _answered(services, fake)
    assert bridge.update_kinds() == ["message", "message_reaction"]
    sent_before = len(fake.of("sendMessage"))

    async def react(old, new, update_id):
        await bridge.process_update(_reaction(telegram_id, old, new, update_id=update_id))

    run(react([], ["👍"], 81))
    assert _feedback(services, answer_id)[0] == "up"
    run(react(["👍"], ["👎"], 82))
    assert _feedback(services, answer_id)[0] == "down"
    run(react(["👎"], ["🔥"], 83))
    assert _feedback(services, answer_id)[0] is None                       # the thumbs taken back
    run(react(["🔥"], ["🔥", "❤"], 84))
    assert _feedback(services, answer_id)[0] is None
    assert len(fake.of("sendMessage")) == sent_before and "setMessageReaction" not in fake.methods()


def test_reactions_of_anybody_else_or_elsewhere_change_nothing(services):
    fake = BotApi()
    bridge, answer_id, telegram_id = _answered(services, fake)

    async def scenario():
        await bridge.process_update(_reaction(telegram_id, [], ["👎"], user=STRANGER_TG, update_id=90))
        await bridge.process_update(_reaction(telegram_id, [], ["👎"], chat=-100123, kind="group", update_id=91))
        await bridge.process_update(_reaction(telegram_id + 50, [], ["👎"], update_id=92))     # not an answer
        reaction = _reaction(telegram_id, [], ["👎"], update_id=93)
        del reaction["message_reaction"]["user"]                                              # anonymous
        await bridge.process_update(reaction)

    run(scenario())
    assert _feedback(services, answer_id)[0] is None


def test_a_comment_written_on_the_pc_is_kept(services):
    fake = BotApi()
    bridge, answer_id, telegram_id = _answered(services, fake)
    services.conversations.set_feedback(answer_id, "down", "too vague about the frost")
    run(bridge.process_update(_reaction(telegram_id, [], ["👍"])))
    assert _feedback(services, answer_id) == ("up", "too vague about the frost")


def test_only_the_latest_answers_are_remembered(services):
    fake = BotApi()
    bridge, answer_id, telegram_id = _answered(services, fake)
    bridge.part("reactions").remember(list(range(10_000, 10_000 + MAX_REMEMBERED)), "another-answer")
    answers = bridge.load_state().answers
    assert len(answers) == MAX_REMEMBERED and str(telegram_id) not in answers


def test_switched_off_reactions_are_not_asked_for_and_change_nothing(services):
    fake = BotApi()

    async def scenario():
        bridge = await paired_bridge(services, fake, StoringRunner(services))
        await bridge.process_update(_update(2, OWNER_TG, "when do I sow the beans?"))
        await bridge.process_update(_reaction(3, [], ["👍"]))
        await bridge.fetch(bridge.load_state())
        return bridge

    bridge = run(scenario())
    chat = bridge.load_state().conversation_id
    answer = [m for m in services.conversations.list_messages(chat) if m["role"] == "assistant"][-1]
    assert _feedback(services, answer["id"])[0] is None and bridge.load_state().answers == {}
    assert fake.of("getUpdates")[-1]["allowed_updates"] == ["message"] and bridge._parts == {}
