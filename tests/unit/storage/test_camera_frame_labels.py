"""
Camera / screen frame labels (interface.camera_frame_labels, off until its A/B): the frame of the latest user message is
named as the one of now with its time, the earlier ones as earlier (time, thumbnail or kept); an earlier frame's line
never changes when newer frames arrive (prefix cache); off = the history rendered exactly as before.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from PIL import Image

from engine.llm.context.context_builder import ContextBuilder
from engine.storage.camera_frames import (CAMERA_KEPT_ORIGIN, CAMERA_ORIGIN, frame_identity, frame_labels,
                                          save_camera_frame)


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
    assert labels["b"] == ("[Camera frame of now, taken at 14:05:12: this is what the camera shows now; the frames in "
                           "earlier messages are older (the latest of them taken 3 minutes before this one).]")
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
