"""
Owner request (2026-11-02, from Telegram): "fai in modo che possa davvero sempre usare le periferiche telecamera
microfono". The channel paired with the owner has the home computer's camera and microphone and nothing else of it;
any other channel has neither. And the channel's own note never becomes a memory of his (live 2026-11-02: "the user
cannot use the computer from his location").
"""

import asyncio

from engine.integrations.channels.common import (CHANNEL_CLIENT, CHANNEL_NOTE, OWNER_CHANNEL_NOTE, OWNER_SENSE_TOOLS,
                                                 channel_tools)
from engine.memory.correction_learner import clean_user_text
from engine.tools.framework.base import ToolContext
from engine.tools.media import microphone
from engine.tools.media.camera import LookThroughCameraTool


async def _emit(event):
    return None


def test_only_the_owners_channel_has_the_camera_and_the_microphone(services):
    names = {tool.name for tool in channel_tools(services, owner=True)}
    assert set(OWNER_SENSE_TOOLS) <= names
    assert not set(OWNER_SENSE_TOOLS) & {tool.name for tool in channel_tools(services)}


def test_the_owners_channel_turn_takes_the_photo_on_the_home_computer(services, monkeypatch):
    from engine.domains.everyday.cameras import local_webcam

    async def fake_capture(target):
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"\xff\xd8jpeg")
        return target

    async def describe_path(path, prompt):
        return "A desk with a lamp"

    monkeypatch.setattr(local_webcam, "capture", fake_capture)
    monkeypatch.setattr(services.vision, "describe_path", describe_path)
    context = ToolContext(conversation_id="c-tg", model_name="m", services=services, emit=_emit, restricted=True)
    context.client = CHANNEL_CLIENT                     # not interactive, restricted: still the engine's photo
    result = asyncio.run(LookThroughCameraTool().run({"question": "cosa vedi?"}, context))
    assert result.ok and not result.end_turn and not result.cards and result.files
    assert "lamp" in result.output


def test_listen_here_tells_the_level_of_the_sample(services, monkeypatch):
    from engine.assistant.speech import microphone as capture

    seen = []

    async def fake_capture(seconds, timeout=capture.CAPTURE_TIMEOUT_S):
        seen.append(seconds)
        return (b"\x00\x10\x00\xf0") * 8000                  # a square wave at 1/8 of full scale: about -18 dBFS

    monkeypatch.setattr(capture, "capture", fake_capture)
    context = ToolContext(conversation_id="c-tg", model_name="m", services=services, emit=_emit)
    result = asyncio.run(microphone.ListenHereTool().run({}, context))
    assert result.ok and seen == [microphone.LISTEN_S] and "-18.1 dBFS" in result.output and "clear sound" in result.output


def test_listen_here_says_why_when_no_microphone(services, monkeypatch):
    from engine.assistant.speech import microphone as capture

    async def no_device(seconds, timeout=capture.CAPTURE_TIMEOUT_S):
        raise capture.MicrophoneUnavailable("no microphone found on this computer")

    monkeypatch.setattr(capture, "capture", no_device)
    context = ToolContext(conversation_id="c", model_name="m", services=services, emit=_emit)
    result = asyncio.run(microphone.ListenHereTool().run({}, context))
    assert not result.ok and "no microphone" in result.output


def test_a_channel_note_is_never_his_words():
    said = "Mi mandi un immagine della webcam"
    for note in (CHANNEL_NOTE, OWNER_CHANNEL_NOTE):
        assert clean_user_text(note.format(channel="Telegram") + said) == said


def test_the_channel_note_is_never_the_goal_of_the_request():
    """Live 2026-11-02: every Telegram request had the channel's note as its goal and a constraint."""
    from engine.agents.intent.builder import build_contract

    contract = build_contract(CHANNEL_NOTE.format(channel="Telegram") + "Mi mandi un immagine della webcam")
    assert "Message sent" not in (contract.goal or "") and not any("Message sent" in c for c in contract.constraints)
