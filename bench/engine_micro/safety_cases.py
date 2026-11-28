"""The home-safety micro-benchmark cases (HS6-HS9): the per-turn and per-frame costs on the CPU, no model, no GPU."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Callable

T0 = 1_760_000_000.0


def _body(cx: float, wrists: tuple | None = None) -> dict:
    """One person as the pose helper gives it (skeleton.py: {MediaPipe index: (x, y, z, visibility)})."""
    body = {0: (cx, 0.32, 0.0, 0.99), 11: (cx + 0.06, 0.4, 0.0, 0.99), 12: (cx - 0.06, 0.4, 0.0, 0.99),
            23: (cx + 0.05, 0.6, 0.0, 0.99), 24: (cx - 0.05, 0.6, 0.0, 0.99),
            15: (cx + 0.08, 0.6, 0.0, 0.99), 16: (cx - 0.08, 0.6, 0.0, 0.99)}
    if wrists:
        body[15], body[16] = (*wrists[0], 0.0, 0.99), (*wrists[1], 0.0, 0.99)
    return body


def safety_phrase_turn_4000() -> Callable[[], object]:
    """HS6: a 4000-character turn (the most read) checked against three chosen phrases, none in it."""
    from bench.engine_micro.cases import _text
    from engine.assistant.home_safety import phrase

    text, phrases = _text(4000), ["have you seen my blue umbrella", "ombrello blu", "la zia di Bologna"]
    return lambda: phrase.matched(text, phrases)


def safety_skeleton_frame_4() -> Callable[[], object]:
    """HS6 + HS8: one frame of four people through the gesture and the interaction trackers (a 2 s window full)."""
    from engine.assistant.home_safety import gestures, interaction

    gesture, tracker = gestures.GestureTracker("hands_on_head"), interaction.InteractionTracker()
    clock = {"at": T0}
    bodies = [_body(0.15), _body(0.4), _body(0.65, ((0.7, 0.3), (0.6, 0.3))), _body(0.9)]
    for i in range(30):                                     # 2 s of frames at 15 fps already in the window
        tracker.step(T0 + i / 15, bodies)

    def one() -> object:
        clock["at"] += 1 / 15
        gesture.step(clock["at"], bodies)
        return tracker.step(clock["at"], bodies)

    return one


def safety_second_look_mock() -> Callable[[], object]:
    """HS9: the second look's own cost without the model (base64 of a 64 KB frame, the prompt, parse), mock model."""
    from engine.assistant.home_safety import second_look

    async def first_with(capability, preferred=None):
        return SimpleNamespace(name="local-vision", source="ollama")

    async def chat(model, messages, think=False):
        return {"content": '{"verdict": "person_ok", "confidence": 0.6}'}

    services = SimpleNamespace(settings=SimpleNamespace(ollama=SimpleNamespace(vision_model="")),
                               models=SimpleNamespace(first_with=first_with), ollama=SimpleNamespace(chat=chat))
    frame = bytes(range(256)) * 256
    return lambda: asyncio.run(second_look.look(services, frame, 5.0))


CASES: dict[str, Callable[[], Callable[[], object]]] = {
    "safety_phrase_turn_4000": safety_phrase_turn_4000, "safety_skeleton_frame_4": safety_skeleton_frame_4,
    "safety_second_look_mock": safety_second_look_mock}
