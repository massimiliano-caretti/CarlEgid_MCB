"""
Blink Sync Module USB clips and the Blink live view (engine/domains/everyday/cameras/blink_usb.py, blink_live.py),
all with a fake blinkpy: no account, no network, nothing contacted.

  - the USB clip list: only sync modules with a USB drive, newest first, filtered by camera and start time; a blinkpy
    without the manifest, or no USB drive, is a clear error;
  - download: the sync module uploads the clip first (prepare_download), then it is written once into the archive,
    one item per clip with Blink's id; a clip Blink did not deliver leaves no empty file;
  - delete: by default only clips already in the archive; the deleted clip leaves blinkpy's manifest;
  - the live view: blinkpy's relay only on 127.0.0.1, its feed runs until stop(), which closes the relay and the
    feed; a camera blinkpy cannot relay and an old blinkpy are refused with the reason; blinkpy's live-stream
    logger is never left below INFO (its debug lines carry pieces of the session's header).
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

MP4 = b"\x00\x00\x00\x18ftypmp42fake-clip"
NOW = datetime(2026, 12, 10, 8, 0, tzinfo=timezone.utc)


# --------------------------------------------------------------------------- #
# A fake blinkpy: sync modules with a USB drive, cameras with a live stream
# --------------------------------------------------------------------------- #

class FakeItem:
    """blinkpy's LocalStorageMediaItem as the code uses it."""

    def __init__(self, item_id, camera, created, deliver=True):
        self.id, self.name, self.created_at, self.size = item_id, camera, created, "2.1 MB"
        self.deliver, self.prepared, self.deleted = deliver, False, False

    async def prepare_download(self, blink):
        self.prepared = True
        return {"id": 1} if self.deliver else None

    async def download_video(self, blink, file_name):
        assert self.prepared, "the clip is uploaded by the sync module before the download"
        Path(file_name).write_bytes(MP4)
        return True

    async def delete_video(self, blink):
        self.deleted = True
        return True


class FakeUsbSync:
    def __init__(self, items, local_storage=True):
        self.local_storage = local_storage
        self._local_storage = {"manifest": set(items)}
        self.updates = 0
        self.arm, self.online = False, True

    async def update_local_storage_manifest(self):
        self.updates += 1


class FakeLiveStream:
    def __init__(self):
        self.started, self.stopped, self.fed = None, False, False

    async def start(self, host="127.0.0.1", port=None):
        self.started = (host, port)

    @property
    def url(self):
        return f"tcp://{self.started[0]}:40123"

    async def feed(self):
        self.fed = True
        await asyncio.sleep(3600)

    def stop(self):
        self.stopped = True


class FakeLiveCamera:
    battery, temperature_c, wifi_strength, last_record, arm = "ok", 20, -50, "", True

    def __init__(self, server="immis://example"):
        self.server, self.stream = server, None

    async def init_livestream(self):
        if not self.server.startswith("immis://"):
            raise NotImplementedError(f"Unsupported: {self.server}")
        self.stream = FakeLiveStream()
        return self.stream


def _items():
    return [FakeItem(11, "Porch", NOW - timedelta(hours=3)), FakeItem(12, "Garden", NOW - timedelta(hours=2)),
            FakeItem(13, "Porch", NOW - timedelta(hours=1))]


class FakeBlink:
    made: list = []
    syncs: dict = {}
    cameras: dict = {}

    def __init__(self, auth_data):
        FakeBlink.made.append(auth_data)
        self.auth = SimpleNamespace(login_attributes={"token": "t0k"})
        self.sync, self.cameras = FakeBlink.syncs, FakeBlink.cameras

    async def start(self):
        return True


def _run(coroutine):
    return asyncio.run(coroutine)


# --------------------------------------------------------------------------- #
# blink_usb.py
# --------------------------------------------------------------------------- #

def test_usb_clips_listed_newest_first_and_filtered():
    from engine.domains.everyday.cameras import blink_usb

    home, cabin = FakeUsbSync(_items()), FakeUsbSync([FakeItem(99, "Shed", NOW)], local_storage=False)
    blink = SimpleNamespace(sync={"Home": home, "Cabin": cabin})
    clips = _run(blink_usb.list_clips(blink))
    assert [c.id for c in clips] == [13, 12, 11] and home.updates == 1 and cabin.updates == 0   # no USB drive: skipped
    assert clips[0].public() == {"id": 13, "camera": "Porch", "time": "2026-12-10T07:00:00+00:00", "size": "2.1 MB",
                                 "sync_module": "Home", "archived": False}
    assert clips[0].key == "Home:13"
    assert [c.id for c in _run(blink_usb.list_clips(blink, camera="porch"))] == [13, 11]
    assert [c.id for c in _run(blink_usb.list_clips(blink, since=NOW - timedelta(hours=2, minutes=30)))] == [13, 12]


def test_usb_clips_clear_errors():
    from engine.domains.everyday.cameras import blink_usb
    from engine.domains.everyday.cameras.blink import BlinkError

    no_drive = SimpleNamespace(sync={"Home": FakeUsbSync([], local_storage=False)})
    with pytest.raises(BlinkError, match="USB drive"):
        _run(blink_usb.list_clips(no_drive))
    with pytest.raises(BlinkError, match="no Blink sync module named 'Office'"):
        _run(blink_usb.list_clips(no_drive, sync_module="Office"))
    moved = FakeUsbSync([])
    moved._local_storage = {}                                  # a blinkpy that keeps the manifest elsewhere
    with pytest.raises(BlinkError, match="no list of the USB clips"):
        _run(blink_usb.list_clips(SimpleNamespace(sync={"Home": moved})))


def test_usb_download_and_delete(tmp_path):
    from engine.domains.everyday.cameras import blink_usb
    from engine.domains.everyday.cameras.blink import BlinkError

    items = _items()
    sync = FakeUsbSync(items)
    blink = SimpleNamespace(sync={"Home": sync})
    clip = _run(blink_usb.list_clips(blink))[0]
    target = tmp_path / "clip.mp4"
    assert _run(blink_usb.download(blink, clip, target)) == target and target.read_bytes() == MP4
    with pytest.raises(BlinkError, match="nothing is overwritten"):
        _run(blink_usb.download(blink, clip, target))
    lost = blink_usb.UsbClip(14, "Porch", NOW.isoformat(), 1, "Home", FakeItem(14, "Porch", NOW, deliver=False), sync)
    with pytest.raises(BlinkError, match="did not deliver"):
        _run(blink_usb.download(blink, lost, tmp_path / "lost.mp4"))
    assert not (tmp_path / "lost.mp4").exists()
    _run(blink_usb.delete(blink, clip))
    assert items[2].deleted and items[2] not in sync._local_storage["manifest"]


def test_usb_clips_archived_once_and_deleted_only_when_archived(tmp_path):
    from engine.domains.everyday.cameras import blink_usb
    from engine.domains.everyday.cameras.archive import CameraArchive

    items = _items()
    sync = FakeUsbSync(items)
    blink = SimpleNamespace(sync={"Home": sync})
    archive = CameraArchive(tmp_path)
    clips = _run(blink_usb.list_clips(blink))
    first = _run(blink_usb.archive_clips(blink, clips, archive, {13, 77}))
    assert [d["id"] for d in first.done] == [13] and first.missing == [77] and first.problems == []
    stored = archive.items()
    assert len(stored) == 1 and stored[0].source == "blink-usb" and stored[0].data["blink_usb"] == "Home:13"
    assert stored[0].time == "2026-12-10T07:00:00+00:00" and Path(stored[0].files[0]).read_bytes() == MP4
    assert stored[0].id == first.done[0]["item_id"] and blink_usb.archived_keys(archive) == {"Home:13"}
    assert _run(blink_usb.archive_clips(blink, clips, archive, {13})).done == []          # never twice
    newest = _run(blink_usb.archive_clips(blink, clips, archive, limit=1))                # the newest not archived
    assert [d["id"] for d in newest.done] == [12]
    deleted = _run(blink_usb.delete_clips(blink, clips, archive, {13, 11, 77}))
    assert [d["id"] for d in deleted.done] == [13] and deleted.kept == [11] and deleted.missing == [77]
    assert items[2].deleted and not items[0].deleted and items[2] not in sync._local_storage["manifest"]
    forced = _run(blink_usb.delete_clips(blink, clips, archive, {11}, also_not_archived=True))
    assert [d["id"] for d in forced.done] == [11] and items[0].deleted


def test_usb_routes_owner_only_need_the_ok_and_delete_only_archived(isolated_settings, monkeypatch):
    import json

    from fastapi.testclient import TestClient

    from engine.domains.everyday.cameras import blink as blink_module
    from engine.domains.everyday.cameras.archive import CameraArchive
    from engine.domains.framework import dependencies
    from engine.main import create_app

    real = dependencies._engine_module
    monkeypatch.setattr(dependencies, "_engine_module", lambda name: name == "blinkpy" or real(name))
    dependencies.clear_cache()
    items = _items()
    FakeBlink.made, FakeBlink.syncs, FakeBlink.cameras = [], {"Home": FakeUsbSync(items)}, {}
    monkeypatch.setattr(blink_module, "default_factory", FakeBlink)
    app = create_app()
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        services = app.state.services
        blink_module.secret_store(services.settings.paths.data_dir).save(json.dumps({"token": "old"}))
        network = TestClient(app, client=("192.168.1.50", 50000))
        assert network.get("/api/cameras/blink/usb-clips?online_ok=true").status_code in (401, 403)
        assert network.post("/api/cameras/blink/usb-clips/delete", json={"ids": [13], "online_ok": True}) \
            .status_code in (401, 403)
        assert local.get("/api/cameras/blink/usb-clips").status_code == 403 and FakeBlink.made == []
        assert local.post("/api/cameras/blink/usb-clips/delete", json={"ids": []}).status_code == 422
        listed = local.get("/api/cameras/blink/usb-clips?online_ok=true").json()
        assert [c["id"] for c in listed["clips"]] == [13, 12, 11] and listed["total"] == 3
        saved = local.post("/api/cameras/blink/usb-clips/download", json={"ids": [13], "online_ok": True}).json()
        assert [d["id"] for d in saved["done"]] == [13] and saved["problems"] == []
        item = CameraArchive.for_services(services).get(saved["done"][0]["item_id"])
        assert item is not None and Path(item.files[0]).read_bytes() == MP4
        kept = local.post("/api/cameras/blink/usb-clips/delete", json={"ids": [12], "online_ok": True}).json()
        assert kept == {"done": [], "kept": [12], "missing": [], "problems": []} and not items[1].deleted
        gone = local.post("/api/cameras/blink/usb-clips/delete", json={"ids": [13], "online_ok": True}).json()
        assert gone["done"] == [{"id": 13}] and items[2].deleted
        left = local.get("/api/cameras/blink/usb-clips?online_ok=true").json()["clips"]
        assert {c["id"]: c["archived"] for c in left} == {12: False, 11: False}
    dependencies.clear_cache()


# --------------------------------------------------------------------------- #
# blink_live.py
# --------------------------------------------------------------------------- #

def test_live_stream_relayed_on_loopback_and_stopped():
    from engine.domains.everyday.cameras import blink_live

    camera = FakeLiveCamera()
    blink = SimpleNamespace(cameras={"Porch": camera})
    quiet = logging.getLogger("blinkpy.livestream")
    before = quiet.level
    quiet.setLevel(logging.DEBUG)

    async def scenario():
        label, url, stop = await blink_live.open_stream(blink, "porch")
        await asyncio.sleep(0.01)
        assert label == "Porch" and url == "tcp://127.0.0.1:40123" and camera.stream.started == ("127.0.0.1", None)
        assert camera.stream.fed and quiet.getEffectiveLevel() >= logging.INFO
        await stop()
        assert camera.stream.stopped
        await stop()                                            # twice: nothing more happens
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]

    try:
        assert _run(scenario()) == []                           # the feed task ended with the stop
    finally:
        quiet.setLevel(before)


def test_live_stream_refusals():
    from engine.domains.everyday.cameras import blink_live
    from engine.domains.everyday.cameras.blink import BlinkError

    with pytest.raises(BlinkError, match="no Blink camera named 'Attic'"):
        _run(blink_live.open_stream(SimpleNamespace(cameras={"Porch": FakeLiveCamera()}), "Attic"))
    with pytest.raises(BlinkError, match="no live view CarlEgid can relay for Porch"):
        _run(blink_live.open_stream(SimpleNamespace(cameras={"Porch": FakeLiveCamera("rtsps://x")}), "Porch"))
    old = SimpleNamespace(cameras={"Porch": SimpleNamespace()})                       # no init_livestream
    with pytest.raises(BlinkError, match="blinkpy 0.22 or later"):
        _run(blink_live.open_stream(old, "Porch"))
