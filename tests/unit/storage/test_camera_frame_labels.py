"""
Camera / screen frame labels (interface.camera_frame_labels, off until its A/B): the frame of the latest user message is
named as the one of now with its time, the earlier ones as earlier (time, thumbnail or kept); an earlier frame's line
never changes when newer frames arrive (prefix cache); off = the history rendered exactly as before.
"""

from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from engine.llm.context.context_builder import ContextBuilder
from engine.storage.camera_frames import (CAMERA_KEPT_ORIGIN, CAMERA_ORIGIN, CAMERA_THUMB_ORIGIN, MAX_LISTED_AGES,
                                          frame_age, frame_identity, frame_labels, save_camera_frame)


def frame(attachment_id: str, name: str, origin: str = CAMERA_ORIGIN, path: str = "") -> dict:
    return {"id": attachment_id, "kind": "image", "name": name, "origin": origin, "path": path}


def user(seq: int, *attachments: dict, text: str = "look") -> dict:
    return {"seq": seq, "role": "user", "content": text, "attachments": list(attachments)}


def test_only_camera_and_screen_frames_are_recognised():
    assert frame_identity(frame("1", "camera_20261201_140512.jpg"))[0] == "camera"
    assert frame_identity(frame("2", "screen_20261201_140512__1.jpg"))[0] == "screen"
    assert frame_identity(frame("3", "camera_20261201_140512.jpg", origin="upload")) is None     # a user's own photo
    assert frame_identity(frame("4", "holiday.jpg")) is None
    assert frame_identity({**frame("5", "camera_20261201_140512.jpg"), "kind": "document"}) is None
    assert frame_identity(frame("6", "camera_20261399_999999.jpg")) is None                     # not a real time


def test_latest_frame_is_now_and_earlier_frames_keep_their_line():
    first = user(1, frame("a", "camera_20261201_140210.jpg"))
    second = user(3, frame("b", "camera_20261201_140512.jpg"))
    reply = {"seq": 2, "role": "assistant", "content": "a cup"}
    labels = frame_labels([first, reply, second])
    assert labels["b"] == ("[Camera frame of now, taken at 14:05:12: this is what the camera shows now; the frame in "
                           "an earlier message is older, taken 3 min 2 s before this one.]")
    assert labels["a"] == ("[Earlier camera frame, taken at 14:02:10, reduced to a thumbnail: not what the camera "
                           "shows now.]")
    third = user(5, frame("c", "screen_20261201_141000.jpg", origin=CAMERA_KEPT_ORIGIN))
    later = frame_labels([first, reply, second, {"seq": 4, "role": "assistant", "content": "ok"}, third])
    assert later["a"] == labels["a"]                            # an earlier line never changes: the prefix cache holds
    assert later["b"].startswith("[Earlier camera frame, taken at 14:05:12, reduced to a thumbnail")
    assert later["c"].startswith("[Screen frame of now, taken at 14:10:00: this is what the shared screen shows now")


def test_a_message_without_a_frame_leaves_no_frame_of_now():
    kept = user(1, frame("a", "screen_20261201_140210.jpg", origin=CAMERA_KEPT_ORIGIN))
    labels = frame_labels([kept, user(3, text="and now?")])
    assert labels == {"a": "[Earlier screen frame, taken at 14:02:10, kept at full size: not what the shared screen "
                           "shows now.]"}
    assert frame_labels([user(1, text="hi")]) == {} and frame_labels([]) == {}


def test_first_frame_has_no_gap_line():
    labels = frame_labels([user(1, frame("a", "camera_20261201_140210.jpg"))])
    assert labels["a"] == "[Camera frame of now, taken at 14:02:10: this is what the camera shows now.]"


def test_frame_age_is_exact_for_frames_seconds_apart():
    assert [frame_age(timedelta(seconds=s)) for s in (0, 8, 59, 60, 80, 599, 600, 3599, 3600, 7500, 86400 * 3)] == \
        ["0 s", "8 s", "59 s", "1 min", "1 min 20 s", "9 min 59 s", "10 min", "59 min", "1 h", "2 h 5 min", "3 days"]
    assert frame_age(timedelta(seconds=-5)) == "0 s"


def test_the_frame_of_now_names_the_ages_of_the_earlier_ones():
    # live commentary: a camera frame every few seconds, then a shared-screen frame
    names = ["camera_20261201_120403.jpg", "camera_20261201_120411.jpg", "screen_20261201_120423.jpg"]
    history = [user(i, frame(str(i), name)) for i, name in enumerate(names)] + \
        [user(9, frame("now", "camera_20261201_120431.jpg"))]
    labels = frame_labels(history)
    assert labels["now"] == ("[Camera frame of now, taken at 12:04:31: this is what the camera shows now; the frames "
                             "in earlier messages are older, taken 8 s, 20 s and 28 s before this one.]")
    assert labels["0"] == ("[Earlier camera frame, taken at 12:04:03, reduced to a thumbnail: not what the camera "
                           "shows now.]")                       # no age: its line never changes (prefix cache)
    assert labels["2"].startswith("[Earlier screen frame, taken at 12:04:23")


def test_only_the_latest_earlier_ages_are_listed():
    history = [user(i, frame(str(i), f"camera_20261201_1200{i:02d}.jpg")) for i in range(7)] + \
        [user(9, frame("now", "camera_20261201_120100.jpg"))]
    assert frame_labels(history)["now"] == (
        "[Camera frame of now, taken at 12:01:00: this is what the camera shows now; the frames in earlier messages "
        "are older, the latest 4 taken 54 s, 55 s, 56 s and 57 s before this one, 3 more before them.]")
    assert MAX_LISTED_AGES == 4


def test_an_earlier_frame_after_now_gets_no_age():
    """A clock set back between two frames: no negative age, the line says only what is now."""
    history = [user(1, frame("a", "camera_20261201_140510.jpg")), user(2, frame("b", "camera_20261201_140210.jpg"))]
    assert frame_labels(history)["b"] == "[Camera frame of now, taken at 14:02:10: this is what the camera shows now.]"


def _jpeg(tmp_path, name: str) -> str:
    path = tmp_path / name
    Image.new("RGB", (32, 24), (10, 200, 10)).save(path, format="JPEG")
    return str(path)


def test_builder_writes_the_labels_only_when_on(tmp_path):
    first = user(1, frame("a", "camera_20261201_140210.jpg", path=_jpeg(tmp_path, "camera_20261201_140210.jpg")))
    second = user(2, frame("b", "camera_20261201_140512.jpg", path=_jpeg(tmp_path, "camera_20261201_140512.jpg")))
    model = SimpleNamespace(name="vision", has_vision=True, has_tools=True, context_length=8192, whole_cache=False)
    builder = ContextBuilder(8192)

    off = asyncio.run(builder.convert_and_split([first, second], model, 6000)).kept
    assert all("frame of now" not in m["content"] and "Earlier camera frame" not in m["content"] for m in off)

    builder.frame_labeler = frame_labels
    on = asyncio.run(builder.convert_and_split([first, second], model, 6000, state_key="on")).kept
    assert "[Earlier camera frame, taken at 14:02:10" in on[0]["content"] and len(on[0]["images"]) == 1
    assert "[Camera frame of now, taken at 14:05:12" in on[1]["content"] and len(on[1]["images"]) == 1
    # the label follows the image's own line, and the rest of the message is the same as with the labels off
    assert on[1]["content"].replace("\n" + frame_labels([first, second])["b"], "") == off[1]["content"]

    builder.frame_labeler = lambda history: {}               # the container's labeler with the setting off
    assert asyncio.run(builder.convert_and_split([first, second], model, 6000, state_key="x")).kept == off


def test_saved_frames_are_labelled(services):
    chat = services.conversations.create_conversation()
    import io
    data = io.BytesIO()
    Image.new("RGB", (64, 48), (0, 0, 255)).save(data, format="PNG")
    saved = save_camera_frame(services.files, chat["id"], data.getvalue(), keep=False, max_px=1024)
    assert frame_identity(saved) is not None                 # the attachment exactly as the frame route stores it
    assert "frame of now" in frame_labels([user(1, saved)])[saved["id"]]


def test_container_labeler_reads_the_setting_at_every_build():
    from engine.app.container import _frame_labeler

    services = SimpleNamespace(settings=SimpleNamespace(interface=SimpleNamespace(camera_frame_labels=False)))
    labeler = _frame_labeler(lambda: services.settings)
    history = [user(1, frame("a", "camera_20261201_140210.jpg"))]
    assert labeler(history) == {}
    services.settings.interface.camera_frame_labels = True       # switched on in Settings: no restart needed
    assert "frame of now" in labeler(history)["a"]


def test_off_the_prompt_is_byte_identical_to_a_builder_without_labels(tmp_path):
    """
    The setting off (its default, in the code and in config/settings.yaml): every message the model reads is byte for
    byte the one a builder with no labeler at all renders (the prompt of before F061), on a history with camera and
    screen frames, a thumbnail, a kept frame, a message without a frame and an answer.
    """
    import yaml

    from engine.app.container import _frame_labeler
    from engine.core.settings.root import InterfaceSettings

    defaults = yaml.safe_load((Path(__file__).resolve().parents[3] / "config" / "settings.yaml").read_text("utf-8"))
    assert defaults["interface"]["camera_frame_labels"] is False and InterfaceSettings().camera_frame_labels is False
    shot = lambda i, name, origin=CAMERA_ORIGIN: frame(str(i), name, origin, _jpeg(tmp_path, name))  # noqa: E731
    history = [
        {**user(1, shot(1, "camera_20261201_120403.jpg", CAMERA_THUMB_ORIGIN)), "created_at": "2026-12-01T11:04:03Z"},
        {"seq": 2, "role": "assistant", "content": "a cup", "created_at": "2026-12-01T11:04:05Z"},
        user(3, shot(3, "screen_20261201_120423.jpg", CAMERA_KEPT_ORIGIN), text="and the screen?"),
        user(4, text="thanks"),
        user(5, shot(5, "camera_20261201_120431.jpg"), shot(6, "screen_20261201_120431__1.jpg")),
    ]
    model = SimpleNamespace(name="vision", has_vision=True, has_tools=True, context_length=8192, whole_cache=False)
    settings = SimpleNamespace(interface=InterfaceSettings())

    def rendered(labeler) -> str:
        builder = ContextBuilder(8192)
        builder.frame_labeler = labeler
        split = asyncio.run(builder.convert_and_split([dict(m) for m in history], model, 6000, state_key="t"))
        return json.dumps(split.kept, sort_keys=True)

    before = rendered(None)
    assert rendered(_frame_labeler(lambda: settings)) == before                   # off: not one byte differs
    settings.interface.camera_frame_labels = True
    on = rendered(_frame_labeler(lambda: settings))
    assert on != before and "Camera frame of now, taken at 12:04:31" in on and "taken 8 s and 28 s before" in on
