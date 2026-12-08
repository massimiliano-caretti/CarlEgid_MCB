"""
Settings > release and the Parakeet speech worker (engine/app/release.py): stopping the worker waits for its program
to end (up to 5 s, engine/assistant/speech/parakeet_worker.py), so it runs in a thread, never on the event loop
(every chat's stream would stand still meanwhile).
"""

from __future__ import annotations

import asyncio
import inspect
import threading


def test_the_parakeet_worker_is_stopped_off_the_event_loop(services, monkeypatch):
    from engine.app.release import build_registry

    seen: dict = {}

    def release() -> int:
        seen["thread"] = threading.current_thread()
        return 1

    monkeypatch.setattr(services.stt, "release_parakeet", release)
    monkeypatch.setattr(services.stt, "parakeet_running", lambda: 1)
    item = build_registry(services)._items["Parakeet speech worker"]
    assert item.loaded() == 1

    async def scenario():
        freed = item.release()
        return threading.current_thread(), (await freed if inspect.isawaitable(freed) else freed)

    loop_thread, freed = asyncio.run(scenario())
    assert freed == 1
    assert seen["thread"] is not loop_thread
