"""
"Answer now, AppliCE later" on the paired phone (engine/integrations/channels/outbound.py replicate_turn,
engine/assistant/artifacts/answer_first.py): the live replica of a PC turn sends the short answer as soon as it is
saved (its message_end carries "answer_first"), then, when the turn ends, "I made the AppliCE ..." and the build's
final message; a turn without that mark is replicated as before. Against a fake Bot API: nothing reaches Telegram.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.assistant.artifacts.service import artifact_service
from engine.core import stream_events
from engine.tools.artifacts.common import card
from tests.support.telegram_fake import BotApi, paired_bridge, run

SHORT = "I am making the AppliCE now. It covers the stages of the water cycle"
FINAL = "Done: it is in the panel"


def _turn(services, marked: bool, stopped: bool = False) -> tuple[str, list]:
    """A PC chat whose turn gave the short answer, then the build's final message with the AppliCE card."""
    made = artifact_service(services).create(None, "Water cycle", [{"path": "slides.md", "content": "# One"}],
                                             "slides")
    chat = services.conversations.create_conversation(title="Lessons")["id"]
    services.conversations.add_message(chat, "user", "Make the slides on the water cycle")
    short = services.conversations.add_message(chat, "assistant", SHORT)
    if not stopped:
        services.conversations.add_message(chat, "assistant", FINAL, attachments=[card(made)])
    events = [stream_events.message_start("m1", "model"), stream_events.token(SHORT),
              stream_events.message_end({**short, **({"answer_first": True} if marked else {})})]
    if not stopped:
        events += [stream_events.message_start("m2", "model"), stream_events.token(FINAL),
                   stream_events.message_end({"id": "m2", "role": "assistant", "content": FINAL})]
    return chat, events


def _replicate(services, fake: BotApi, marked: bool, stopped: bool = False) -> list[str]:
    async def scenario():
        bridge = await paired_bridge(services, fake)
        chat, events = _turn(services, marked, stopped)
        queue: asyncio.Queue = asyncio.Queue()
        for event in events:
            queue.put_nowait(event)
        queue.put_nowait(None)
        await bridge.replicate_turn(chat, SimpleNamespace(message="Make the slides on the water cycle",
                                                          language=None), queue)
    run(scenario())
    return [str(body.get("text") or "") for body in fake.sent]


def test_the_short_answer_goes_at_once_then_the_applice_is_announced(services):
    sent = _replicate(services, BotApi(), marked=True)
    assert "On the PC" in sent[0]
    texts = sent[1:]
    assert texts[0].startswith("I am making the AppliCE now")                  # before the build's final message
    assert any("I made the AppliCE" in text and "Water cycle" in text for text in texts)
    assert texts[-1].startswith("Done: it is in the panel")
    assert sum(1 for text in texts if text.startswith("I am making")) == 1      # never twice


def test_a_turn_without_the_mark_is_replicated_as_before(services):
    sent = _replicate(services, BotApi(), marked=False)
    assert not any("I made the AppliCE" in text for text in sent)
    assert [text for text in sent[1:]] == [text for text in sent[1:] if text.startswith("Done: it is in the panel")]


def test_a_stopped_build_does_not_send_the_short_answer_twice(services):
    sent = _replicate(services, BotApi(), marked=True, stopped=True)
    assert sum(1 for text in sent if text.startswith("I am making")) == 1
    assert not any("I made the AppliCE" in text for text in sent)
