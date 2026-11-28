"""
UNS-23: trust_remote_code approvals. Only an exact repository and 40-hex commit can be approved; an approval is
stored (0600), found again after a reload, revoked by marking it (the record stays) and never matches another
commit; the source of a local folder comes from the Hub page's record or the Hugging Face cache layout.
"""

from __future__ import annotations

import stat

import pytest

from engine.security.model_scan import remote_code

COMMIT = "0123456789abcdef0123456789abcdef01234567"


def test_only_an_exact_repository_and_commit_can_be_approved(tmp_path):
    for repo, revision in (("acme/tiny", "main"), ("acme/tiny", "v1.0"), ("tiny", COMMIT), ("../x/y", COMMIT),
                           ("acme/tiny", COMMIT[:12])):
        with pytest.raises(ValueError):
            remote_code.approve(tmp_path, repo, revision)
    assert remote_code.allowed(tmp_path, "acme/tiny", "main") is False
    assert remote_code.listing(tmp_path) == []


def test_approve_revoke_and_the_record_that_stays(tmp_path):
    assert not remote_code.allowed(tmp_path, "acme/tiny", COMMIT)
    item = remote_code.approve(tmp_path, "acme/tiny", COMMIT.upper(), [{"name": "modeling.py", "size": 10}], "owner")
    assert item["revision"] == COMMIT and item["files"] == [{"name": "modeling.py", "size": 10}]
    assert remote_code.approve(tmp_path, "acme/tiny", COMMIT) == item                      # once
    assert remote_code.allowed(tmp_path, "acme/tiny", COMMIT)
    assert not remote_code.allowed(tmp_path, "acme/tiny", "f" * 40)                         # another commit
    assert not remote_code.allowed(tmp_path, "acme/other", COMMIT)
    assert stat.S_IMODE((tmp_path / remote_code.FILE).stat().st_mode) == 0o600
    assert remote_code.revoke(tmp_path, "acme/tiny", COMMIT) is True
    assert remote_code.revoke(tmp_path, "acme/tiny", COMMIT) is False
    assert not remote_code.allowed(tmp_path, "acme/tiny", COMMIT)
    kept = remote_code.listing(tmp_path)
    assert len(kept) == 1 and kept[0]["revoked_at"]
    again = remote_code.approve(tmp_path, "acme/tiny", COMMIT)
    assert again["revoked_at"] is None and len(remote_code.listing(tmp_path)) == 2


def test_the_source_of_a_local_folder(tmp_path):
    cache = tmp_path / "models--acme--tiny-chat" / "snapshots" / COMMIT
    cache.mkdir(parents=True)
    assert remote_code.source_of(cache) == {"repo": "acme/tiny-chat", "revision": COMMIT, "from": "huggingface cache"}
    folder = tmp_path / "tiny"
    folder.mkdir()
    assert remote_code.source_of(folder) == {}
    remote_code.write_source(folder, "acme/tiny", COMMIT, {"a.gguf": "1" * 64})
    remote_code.write_source(folder, "acme/tiny", COMMIT, {"b.gguf": "2" * 64})
    assert remote_code.source_of(folder) == {"repo": "acme/tiny", "revision": COMMIT, "from": remote_code.SOURCE_FILE}
    import json
    record = json.loads((folder / remote_code.SOURCE_FILE).read_text())
    assert record["files"] == {"a.gguf": "1" * 64, "b.gguf": "2" * 64}
    remote_code.write_source(folder, "acme/tiny", "f" * 40, {"c.gguf": "3" * 64})     # a new commit: its own files
    assert json.loads((folder / remote_code.SOURCE_FILE).read_text())["files"] == {"c.gguf": "3" * 64}
