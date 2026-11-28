"""/api/ps under-reports a MoE model's size (live 2026-10-25: lfm2.5:24b "6039 MB, 96% in GPU" for a 13853 MB file)."""

from __future__ import annotations

import asyncio
import types

from engine.llm.backends.ps_sizes import whole_sizes

MB = 2 ** 20


def _client(tags, calls):
    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {"models": tags}

    class Http:
        async def get(self, url, timeout=None):
            calls.append(url)
            return Response()

    client = types.SimpleNamespace(_base_url="http://ollama", _client=lambda: Http())
    return client


def test_an_undercounted_model_gets_its_file_size_once_per_digest():
    calls = []
    client = _client([{"digest": "a", "size": 13853 * MB}, {"digest": "q", "size": 3240 * MB}], calls)
    ps = [{"name": "lfm2.5:24b", "digest": "a", "size": 6039 * MB, "size_vram": 5786 * MB},
          {"name": "qwen3.5:4b", "digest": "q", "size": 3091 * MB, "size_vram": 3091 * MB}]
    fixed = asyncio.run(whole_sizes(client, ps))
    assert fixed[0]["size"] == 13853 * MB and fixed[0]["size_reported"] == 6039 * MB
    assert fixed[1] == ps[1]                                     # 95% of its file: as reported
    asyncio.run(whole_sizes(client, ps))
    assert len(calls) == 1                                       # /api/tags read once per new digest


def test_without_tags_nothing_changes():
    class Broken:
        async def get(self, url, timeout=None):
            raise OSError("down")

    client = types.SimpleNamespace(_base_url="http://ollama", _client=lambda: Broken())
    ps = [{"name": "m", "digest": "x", "size": 10, "size_vram": 10}]
    assert asyncio.run(whole_sizes(client, ps)) == ps


def test_a_failed_tags_call_is_retried_later_not_given_up(monkeypatch):
    """Review 2026-10-29: one failed /api/tags marked every digest as asked, disabling the fix until a restart."""
    import engine.llm.backends.ps_sizes as ps_sizes

    calls, broken = [], [True]
    good = _client([{"digest": "a", "size": 13853 * MB}], calls)._client()

    class Flaky:
        async def get(self, url, timeout=None):
            if broken[0]:
                calls.append(url)
                raise OSError("busy")
            return await good.get(url, timeout)

    clock = [1000.0]
    monkeypatch.setattr(ps_sizes.time, "monotonic", lambda: clock[0])
    client = types.SimpleNamespace(_base_url="http://ollama", _client=lambda: Flaky())
    ps = [{"name": "lfm2.5:24b", "digest": "a", "size": 6039 * MB, "size_vram": 5786 * MB}]
    assert asyncio.run(whole_sizes(client, ps)) == ps
    assert asyncio.run(whole_sizes(client, ps)) == ps and len(calls) == 1      # no retry inside the back-off
    broken[0], clock[0] = False, clock[0] + ps_sizes.RETRY_AFTER_S
    assert asyncio.run(whole_sizes(client, ps))[0]["size"] == 13853 * MB
