"""
UNS-D1: the owner's Hugging Face token (engine/domains/science/mlresearch/model_hub/hub_token.py), built and OFF by
default, against the fake Hub (tests/support/fake_hub.py: no network):

  - off (the default): nothing is stored, a token file already there is never read or sent, and a download's requests
    are the very same as with no token code at all (every header compared);
  - on: the token is stored in data/secrets (mode 600), the engine says only whether one is stored, and it goes with
    the download of a gated repository's file only: a public repository's download and the repository's page carry
    none;
  - a malformed token is refused; removing it works with the switch off too.
"""

from __future__ import annotations

import asyncio
import os
import stat
from types import SimpleNamespace

import pytest

from engine.domains.science.mlresearch.model_hub import downloads, hf_api, hub_token, repo_view
from tests.support.fake_hub import REPO, FakeHub

TOKEN = "hf_" + "a1B2" * 9


def settings_for(tmp_path, on: bool):
    return SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path),
                           integrations={"huggingface": {"token_enabled": on}} if on else {})


def run(coroutine):
    return asyncio.run(coroutine)


def _hub(monkeypatch, **options) -> FakeHub:
    fake = FakeHub(**options)
    monkeypatch.setattr(hf_api, "TRANSPORT", fake.transport())
    repo_view.reset()
    return fake


def _download(tmp_path, settings, hub_auth=True) -> downloads.Job:
    queue = downloads.Downloads(tmp_path / "records.jsonl")
    if hub_auth:
        queue.hub_auth = lambda gated: hub_token.gated_headers(settings, gated)

    async def go():
        info = (await repo_view.load(REPO))["info"]
        consent = queue.prepare(info, "tiny-chat-Q4_K_M.gguf", tmp_path / "models")
        job = queue.start(consent["token"], None)
        while job.state in ("queued", "running", "checking"):
            await asyncio.sleep(0.01)
        return job
    return run(go())


def _headers(fake: FakeHub) -> list[dict]:
    return [{key: value for key, value in request.headers.items()} for request in fake.requests]


def test_off_by_default_nothing_is_stored_or_sent(tmp_path, monkeypatch):
    off = settings_for(tmp_path, on=False)
    assert hub_token.state(off) == {"enabled": False, "stored": False}
    with pytest.raises(hub_token.TokenOff):
        hub_token.save(off, TOKEN)
    assert not (tmp_path / "secrets").exists()
    hub_token._store(settings_for(tmp_path, on=True)).save(TOKEN)       # a token left from an earlier switch-on
    assert hub_token.gated_headers(off, True) == {}

    without = _hub(monkeypatch, gated=True, token=TOKEN)
    plain = _download(tmp_path / "a", off, hub_auth=False)              # as before UNS-D1: no token code at all
    with_code = _hub(monkeypatch, gated=True, token=TOKEN)
    switched_off = _download(tmp_path / "b", off)
    assert plain.state == switched_off.state == "failed" and plain.error == switched_off.error and "gated" in plain.error
    assert _headers(without) == _headers(with_code)                      # byte for byte the same requests
    assert all("authorization" not in headers for headers in _headers(with_code))
    assert "gated" not in switched_off.public()


def test_on_the_token_goes_with_a_gated_download_only(tmp_path, monkeypatch):
    on = settings_for(tmp_path, on=True)
    hub_token.save(on, TOKEN)
    secret = tmp_path / "secrets" / "huggingface_token"
    assert secret.read_text() == TOKEN and stat.S_IMODE(os.stat(secret).st_mode) == 0o600
    assert hub_token.state(on) == {"enabled": True, "stored": True}
    assert hub_token.gated_headers(on, False) == {}
    assert hub_token.gated_headers(on, True) == {"Authorization": f"Bearer {TOKEN}"}

    gated = _hub(monkeypatch, gated=True, token=TOKEN)
    job = _download(tmp_path / "g", on)
    assert job.state == "done", job.error
    sent = [request for request in gated.requests if request.headers.get("authorization")]
    assert sent and all(f"/{REPO}/resolve/" in request.url.path for request in sent)   # the file only, not the page
    assert TOKEN not in (tmp_path / "g" / "records.jsonl").read_text() and "gated" not in job.public()

    public = _hub(monkeypatch, gated=False)
    assert _download(tmp_path / "p", on).state == "done"
    assert all("authorization" not in headers for headers in _headers(public))


def test_a_malformed_token_is_refused_and_remove_works_off_too(tmp_path):
    on = settings_for(tmp_path, on=True)
    for bad in ("", "short", "hf_with space inside", "hf_" + "x" * 300, "line\nbreak_token"):
        with pytest.raises(ValueError):
            hub_token.save(on, bad)
    hub_token.save(on, TOKEN)
    hub_token.delete(settings_for(tmp_path, on=False))
    assert hub_token.state(on) == {"enabled": True, "stored": False}
