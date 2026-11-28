"""
UNS-11: what the Media studio says each action needs, from cheap checks only (no model loaded, nothing downloaded):
a tool missing from the registry makes its action unavailable; ffmpeg, the ComfyUI models, the speech model and the
translation switch are named when missing; the one-time speech model download is offered to the owner only, never to
a network user; the page's event stream sends the jobs at once and again after a change, throttled.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.api.media_studio import jobs, readiness
from engine.api.routes.files import media_studio as routes


def _services(tools=("text_to_audio", "transcribe_audio", "generate_music", "audio_file"), comfy=None, on_disk=False):
    settings = SimpleNamespace(comfyui=SimpleNamespace(music_model={}, video_model={}),
                               translation=SimpleNamespace(mt_engine="none"), speech=None)
    return SimpleNamespace(settings=settings, comfy=comfy,
                           tools=SimpleNamespace(get=lambda name: object() if name in tools else None),
                           stt=SimpleNamespace(fast_model_on_disk=lambda: on_disk),
                           tts=SimpleNamespace(available_voices=lambda: ["paola"]))


def test_the_report_names_what_is_missing(monkeypatch):
    monkeypatch.setattr("engine.core.platform.os_support.find_program", lambda name: None)
    monkeypatch.setattr(readiness, "tool_for", lambda services, op, context: services.tools.get(op.tool))
    owner = SimpleNamespace(restricted=False, user_id=None)
    found = readiness.report(_services(), owner)
    assert found["speak"] == {"available": True, "missing": [], "consent": ""}
    assert found["video_generate"]["available"] is False and found["video_generate"]["missing"] == []
    assert [item["text"] for item in found["convert"]["missing"]] == ["ffmpeg is not installed on this computer"]
    assert "ComfyUI" in found["music"]["missing"][0]["text"]
    assert found["transcribe"]["consent"] == "speech_model"
    network = readiness.report(_services(), SimpleNamespace(restricted=True, user_id="u1"))
    assert network["transcribe"]["consent"] == "" and network["transcribe"]["missing"]
    ready = readiness.report(_services(comfy=object(), on_disk=True), owner)
    assert ready["transcribe"]["missing"] == [] and "comfyui.music_model" in ready["music"]["missing"][0]["text"]


def test_the_stream_sends_the_jobs_then_again_after_a_change():
    async def scenario():
        registry = jobs.StudioJobs()
        stream = routes.updates(registry, "u", throttle_s=0.01, keepalive_s=0.05)
        first = await stream.__anext__()
        waiting = asyncio.ensure_future(stream.__anext__())
        await asyncio.sleep(0.02)
        registry.start("u", jobs.Job("j1", "speak", "audio", "c1"), lambda job: asyncio.sleep(0))
        second = await asyncio.wait_for(waiting, 1)
        await stream.aclose()
        return first, second

    first, second = asyncio.run(scenario())
    assert first == 'data: {"jobs": []}\n\n' and '"id": "j1"' in second
