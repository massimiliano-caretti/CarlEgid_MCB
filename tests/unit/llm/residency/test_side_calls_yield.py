"""A side call in flight stops for a chat turn and runs again when the chat is quiet (live: 464 s to a first token)."""

from __future__ import annotations

import asyncio

from engine.llm.residency.residency import ResidencyPolicy
from engine.llm.residency.side_calls import SideCalls, SideCallYielded, make_way


class Client:
    async def list_running(self):
        return [{"name": "big", "size": 100, "size_vram": 100, "context_length": 4096}]


def policy(**kwargs):
    return ResidencyPolicy(Client(), idle_seconds=0, defer_side_calls=True, chat_quiet_seconds=0.01,
                           slots_probe=lambda: 1, **kwargs)


def test_the_job_stops_when_a_turn_comes_and_runs_again_when_the_chat_is_quiet():
    async def scenario():
        residency = policy()
        starts = []

        async def job(choice):
            starts.append(choice.model)
            if len(starts) == 1:
                await asyncio.sleep(30)
            return "saved"

        task = asyncio.create_task(residency.run_aux("big", job, yields=True))
        await asyncio.sleep(0.01)
        residency.turn_started()
        residency.chat_turn_on("big")
        await asyncio.sleep(0.01)
        assert len(starts) == 1 and residency.side_calls.yielded == 1 and not task.done()
        residency.turn_finished("big")
        assert await asyncio.wait_for(task, 5) == "saved"
        assert len(starts) == 2

    asyncio.run(scenario())


def test_a_job_that_does_not_yield_runs_on_and_a_second_slot_stops_nothing():
    async def scenario():
        residency = policy()
        release = asyncio.Event()

        async def job(choice):
            await release.wait()
            return "done"

        task = asyncio.create_task(residency.run_aux("big", job))
        await asyncio.sleep(0.01)
        residency.chat_turn_on("big")
        release.set()
        assert await task == "done"
        two = policy()
        two._slots_probe = lambda: 2
        two.second_slot = "auto"
        release.clear()
        task = asyncio.create_task(two.run_aux("big", job, yields=True))
        await asyncio.sleep(0.01)
        two.chat_turn_on("big")
        release.set()
        assert await task == "done" and two.side_calls.yielded == 0

    asyncio.run(scenario())


def test_cancelling_the_caller_is_not_a_yield_and_off_stops_nothing():
    async def scenario():
        calls = SideCalls()
        caller = asyncio.create_task(calls.run("m", lambda: asyncio.sleep(30)))
        await asyncio.sleep(0)
        caller.cancel()
        try:
            await caller
        except asyncio.CancelledError:
            pass
        assert not calls.models()
        off = SideCalls(enabled=False)
        task = asyncio.create_task(off.run("m", lambda: asyncio.sleep(0, "kept")))
        await asyncio.sleep(0)
        assert off.give_way("m") == 0 and await task == "kept"

    asyncio.run(scenario())


def test_a_call_on_another_model_stops_only_when_the_turn_does_not_fit_beside_it():
    async def scenario():
        for fits, stopped in ((True, 0), (False, 1)):
            residency = policy()

            async def answer(_):
                return fits

            residency.fits_alongside = answer
            task = asyncio.create_task(residency.side_calls.run("aux", lambda: asyncio.sleep(30)))
            await asyncio.sleep(0)
            assert await make_way(residency, "big") == stopped
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_the_exception_says_the_job_gave_way():
    async def scenario():
        calls = SideCalls()
        task = asyncio.create_task(calls.run("m", lambda: asyncio.sleep(30)))
        await asyncio.sleep(0)
        calls.give_way("m")
        try:
            await task
        except SideCallYielded:
            return True

    assert asyncio.run(scenario())
