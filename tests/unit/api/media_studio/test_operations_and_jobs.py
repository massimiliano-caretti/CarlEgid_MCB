"""
UNS-11: the Media studio's catalogue and job registry without the app: only the fields an operation lists reach its
tool (coerced, empty ones dropped, nested options and tags filtered), a missing file is named, the text's paragraphs
become translation segments; the registry keeps the newest jobs, wakes its listeners, stops one job or a chat's;
the GPU admission waits for the chat turns in progress before a generation and holds shared use for the cloned voice; the
page's text never names this computer's folders.
"""

from __future__ import annotations

import asyncio
import contextlib
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.api.media_studio import jobs, operations, runner
from engine.api.media_studio.operations import OPERATIONS, arguments
from engine.security.auth.access_policy import Access


def test_only_the_listed_fields_reach_the_tool():
    built = arguments(OPERATIONS["speak"], {"text": " Hello ", "format": "wav", "voice": "", "path": "/etc/passwd",
                                            "filename": None}, {})
    assert built == {"text": "Hello", "format": "wav"}
    music = arguments(OPERATIONS["music"], {"style": "folk", "seconds": "45", "lyrics": ""}, {})
    assert music == {"style": "folk", "seconds": 45.0}
    trim = arguments(OPERATIONS["edit_trim"], {"start": "1,5", "repeat": "2.0", "format": "flac"}, {"file": "/c/a.wav"})
    assert trim == {"action": "practice", "start": 1.5, "repeat": 2, "format": "flac", "path": "/c/a.wav"}


def test_nested_options_and_tags_are_filtered():
    clean = arguments(OPERATIONS["edit_clean"], {"options": {"denoise": "light", "declip": False, "declick": "true",
                                                             "shell": "rm -rf"}}, {"file": "/c/a.wav"})
    assert clean["options"] == {"denoise": "light", "declick": True}
    tags = arguments(OPERATIONS["edit_tags"], {"tags": {"title": "Song", "cover": "/x.png"}}, {"file": "/c/a.mp3"})
    assert tags == {"action": "edit_tags", "tags": {"title": "Song"}, "path": "/c/a.mp3"}


def test_files_bad_values_and_segments():
    with pytest.raises(ValueError, match="file: choose a file"):
        arguments(OPERATIONS["transcribe"], {"quality": "fast"}, {})
    assert "start_image_path" not in arguments(OPERATIONS["video_generate"], {"prompt": "waves"}, {})
    with pytest.raises(ValueError, match="seconds: a number"):
        arguments(OPERATIONS["music"], {"style": "x", "seconds": "long"}, {})
    built = arguments(OPERATIONS["translate_text"], {"text": "One.\r\n\r\nTwo.\n\n\n", "target_language": "en"}, {})
    assert built == {"action": "translate", "texts": ["One.", "Two."], "target_language": "en"}
    with pytest.raises(ValueError, match="paragraphs"):
        operations.segments("\n\n".join(["p"] * (operations.MAX_SEGMENTS + 1)))


def test_every_operation_names_a_known_tab_and_gpu_use():
    assert {op.tab for op in OPERATIONS.values()} == {"audio", "translate", "video"}
    assert {op.gpu for op in OPERATIONS.values()} <= {"", "generation", "shared", "recognition"}
    assert OPERATIONS["music"].gpu == "generation" and OPERATIONS["speak_voice"].gpu == "shared"
    assert OPERATIONS["separate_stems"].gpu == ""             # separate_audio takes the GPU itself, only when free


def test_the_page_text_names_no_folder_of_this_computer(tmp_path):
    services = SimpleNamespace(settings=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)))
    made = tmp_path / "workspace" / "c1" / "outputs" / "song.mp3"
    text = runner.plain(f"ERROR: done {made} and {tmp_path}/files/c1/in.wav", [made], services)
    assert text == "done song.mp3 and files/c1/in.wav" and str(tmp_path) not in text
    assert runner.drafts_of('DRAFT\nEngine: Argos (it->en)\n[{"source": "Ciao", "draft": "Hello"}]') == \
        [{"source": "Ciao", "draft": "Hello"}]
    assert runner.drafts_of("no json here") is None


def test_the_registry_keeps_the_newest_wakes_listeners_and_stops():
    async def scenario():
        registry = jobs.StudioJobs(keep=2)
        changed = registry.changed("u")
        gate = asyncio.Event()

        async def wait_gate(job):
            await gate.wait()

        async def quick(job):
            registry.update("u", job, text="ok")

        first = registry.start("u", jobs.Job("j1", "speak", "audio", "c1"), quick)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        woke = changed.is_set()
        blocked = registry.start("u", jobs.Job("j2", "music", "audio", "c2"), wait_gate)
        registry.start("u", jobs.Job("j3", "speak", "audio", "c1"), quick)
        await asyncio.sleep(0.01)
        ids = [job["id"] for job in registry.listed("u")]
        stopped = registry.stop("u", "j2")
        await asyncio.sleep(0.01)
        temporary = registry.start("u", jobs.Job("j4", "music", "audio", "tmp"), wait_gate)
        await asyncio.sleep(0)
        ended = await registry.stop_chat("tmp")
        return woke, first.state, ids, stopped, blocked.state, ended, temporary.state, registry.running("u")

    woke, first, ids, stopped, blocked, ended, temporary, running = asyncio.run(scenario())
    assert woke and first == "done"
    assert ids == ["j3", "j2"]                       # j1 (finished, oldest) left the list; j2 still ran
    assert stopped and blocked == "stopped" and ended == 1 and temporary == "stopped" and running == 0


class _Gpu:
    def __init__(self):
        self.shared_uses = 0

    @contextlib.asynccontextmanager
    async def shared(self):
        self.shared_uses += 1
        yield


def test_a_generation_waits_for_the_chat_turn_and_the_cloned_voice_shares_the_gpu(monkeypatch):
    from engine.api.compat import gpu_admission

    monkeypatch.setattr(gpu_admission, "POLL_S", 0.01)
    residency = SimpleNamespace(turn_active=True)
    gpu = _Gpu()
    services = SimpleNamespace(residency=residency, ollama=SimpleNamespace(gpu=gpu),
                               settings=SimpleNamespace(server=None, integrations={}))
    owner = Access(user=None, local=True)

    async def scenario():
        told = []

        async def turn_ends():
            await asyncio.sleep(0.05)
            residency.turn_active = False

        ending = asyncio.create_task(turn_ends())
        async with runner._admitted(services, owner, OPERATIONS["music"], lambda: told.append("waiting")):
            waited = residency.turn_active is False
        await ending
        async with runner._admitted(services, owner, OPERATIONS["speak_voice"], lambda: told.append("again")):
            pass
        async with runner._admitted(services, owner, OPERATIONS["convert"], lambda: told.append("cpu")):
            pass
        return told, waited

    told, waited = asyncio.run(scenario())
    assert told == ["waiting"] and waited and gpu.shared_uses == 1
