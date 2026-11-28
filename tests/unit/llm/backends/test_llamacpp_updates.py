"""
OWN-2 (owner 2026-11-28: an "update llama.cpp" that asks first): engine/llm/backends/llamacpp/updates.py reads the
latest release, offers the build that suits this computer with its files, size and licence, and installs it only for
the size the owner confirmed, checked against the release's SHA-256, unpacked inside its own folder (an archive that
would write outside is refused), found by the build discovery afterwards. Local file:// archives: no network.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import zipfile

import pytest

from engine.llm.backends.llamacpp import updates

RELEASE = {"tag_name": "b7100", "html_url": "https://github.com/ggml-org/llama.cpp/releases/tag/b7100",
           "published_at": "2026-11-27T10:00:00Z", "assets": [
               {"name": "llama-b7100-bin-ubuntu-cuda-12.4-x64.tar.gz", "size": 10, "browser_download_url": "u1"},
               {"name": "llama-b7100-bin-ubuntu-x64.tar.gz", "size": 5, "browser_download_url": "u2"},
               {"name": "llama-b7100-bin-win-cuda-12.4-x64.zip", "size": 7, "browser_download_url": "u3"},
               {"name": "cudart-llama-bin-win-cuda-12.4-x64.zip", "size": 3, "browser_download_url": "u4"},
               {"name": "llama-b7100-bin-macos-arm64.tar.gz", "size": 4, "browser_download_url": "u5"}]}


def test_the_release_and_the_build_that_suits_each_computer():
    release = updates.latest_release(lambda url: RELEASE)
    assert release["tag"] == "b7100" and release["number"] == 7100 and len(release["assets"]) == 5
    linux = updates.offer(release, "cuda", "Linux", installed=7000)
    assert [a["name"] for a in linux["assets"]] == ["llama-b7100-bin-ubuntu-cuda-12.4-x64.tar.gz"]
    assert linux["bytes"] == 10 and linux["newer"] is True and linux["licence"] == "MIT"
    windows = updates.offer(release, "cuda", "Windows")
    assert [a["name"] for a in windows["assets"]] == ["llama-b7100-bin-win-cuda-12.4-x64.zip",
                                                       "cudart-llama-bin-win-cuda-12.4-x64.zip"] and windows["bytes"] == 10
    assert updates.offer(release, "metal", "Darwin")["bytes"] == 4
    assert updates.offer(release, "rocm", "Linux") is None                   # no such build in this release
    assert updates.offer(release, "cuda", "Linux", installed=7100)["newer"] is False


def _tar(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tarred:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tarred.addfile(info, io.BytesIO(data))
    return out.getvalue()


def _asset(tmp_path, name: str, data: bytes, digest: bool = True) -> dict:
    path = tmp_path / "server" / name
    path.parent.mkdir(exist_ok=True)
    path.write_bytes(data)
    return {"name": name, "size": len(data), "url": path.as_uri(),
            "digest": f"sha256:{hashlib.sha256(data).hexdigest()}" if digest else ""}


def test_the_confirmed_build_is_installed_checked_and_found(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(updates.sys, "platform", "linux")
    data = _tar({"build/bin/llama-server": b"#!/bin/sh\n", "build/bin/libggml-cuda.so": b"lib"})
    release = {"tag": "b7100", "number": 7100, "url": "", "assets": [_asset(tmp_path, "llama-b7100-bin-ubuntu-cuda-12.4-x64.tar.gz", data)]}
    proposal = updates.offer(release, "cuda", "Linux")
    with pytest.raises(updates.UpdateError):
        updates.install(proposal, proposal["bytes"] + 1)                    # not what was confirmed
    folder = updates.install(proposal, proposal["bytes"])
    binary = folder / "build" / "bin" / "llama-server"
    assert folder == tmp_path / "share" / "carlegid" / "llama.cpp" / "b7100" and binary.stat().st_mode & 0o111
    assert not list(folder.glob("*.tar.gz")) and not list(folder.glob("*.part"))

    from engine.llm.backends.llamacpp.builds import discover_builds
    from engine.llm.backends.llamacpp.host_probe import HostProbe
    found = discover_builds([str(updates.managed_root())], HostProbe(lambda name: None), ())
    assert any(build.path == str(binary) and "cuda" in build.backends for build in found)


def test_a_wrong_checksum_or_an_escaping_archive_installs_nothing(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "share"))
    monkeypatch.setattr(updates.sys, "platform", "linux")
    bad = _asset(tmp_path, "llama-b7101-bin-ubuntu-x64.tar.gz", _tar({"llama-server": b"x"}))
    bad["digest"] = "sha256:" + "0" * 64
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates.install(updates.offer({"tag": "b7101", "number": 7101, "assets": [bad]}, "cpu", "Linux"), bad["size"])
    escaping = _asset(tmp_path, "llama-b7102-bin-ubuntu-x64.tar.gz", _tar({"../../evil": b"x"}))
    with pytest.raises(updates.UpdateError):
        updates.install(updates.offer({"tag": "b7102", "number": 7102, "assets": [escaping]}, "cpu", "Linux"),
                        escaping["size"])
    assert not (tmp_path / "share" / "evil").exists() and not (tmp_path / "evil").exists()
    zipped = io.BytesIO()
    with zipfile.ZipFile(zipped, "w") as archive:
        archive.writestr("../outside.txt", "x")
    path = tmp_path / "bad.zip"
    path.write_bytes(zipped.getvalue())
    with pytest.raises(updates.UpdateError):
        updates.unpack(path, tmp_path / "into")
    empty = _asset(tmp_path, "llama-b7103-bin-ubuntu-x64.tar.gz", _tar({"README.md": b"x"}))
    with pytest.raises(updates.UpdateError, match="no llama-server"):
        updates.install(updates.offer({"tag": "b7103", "number": 7103, "assets": [empty]}, "cpu", "Linux"),
                        empty["size"])
