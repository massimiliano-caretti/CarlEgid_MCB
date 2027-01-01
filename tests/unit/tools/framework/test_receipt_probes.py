"""
The receipt probes (engine/tools/framework/receipt_probes.py, SG-2): every kind passes on its effect, fails with the
evidence when the effect is not there, and a probe that cannot answer in time or breaks is "not verified" (UNKNOWN),
never a pass nor a failure. No model, no network (the HTTP probe only ever reaches this computer).
"""

from __future__ import annotations

import asyncio
import json
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine.tools.framework import receipt_probes as probes
from engine.tools.framework import receipts as r
from engine.tools.framework.receipts import FAIL, PASS, UNKNOWN

CONTEXT = SimpleNamespace(services=SimpleNamespace())


def outcome(receipt, context=CONTEXT, timeout=probes.DEFAULT_TIMEOUT_S):
    return asyncio.run(probes.check(receipt, context, timeout))


def wav(path: Path, frames: int) -> Path:
    import wave

    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(8000)
        handle.writeframes(b"\x00\x00" * frames)
    return path


def mp4(path: Path, seconds: int) -> Path:
    """A minimal MP4: ftyp, then moov with an mvhd of `seconds` at timescale 1000."""
    mvhd_body = bytes(4) + struct.pack(">IIII", 0, 0, 1000, seconds * 1000) + bytes(80)
    mvhd = struct.pack(">I4s", 8 + len(mvhd_body), b"mvhd") + mvhd_body
    moov = struct.pack(">I4s", 8 + len(mvhd), b"moov") + mvhd
    ftyp = struct.pack(">I4s4sI", 16, b"ftyp", b"isom", 0)
    path.write_bytes(ftyp + moov)
    return path


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #

def test_a_written_file_passes_and_a_missing_or_empty_one_fails(tmp_path):
    made = tmp_path / "report.txt"
    made.write_text("hello")
    assert outcome(r.file_written(made)).status == PASS
    missing = outcome(r.file_written(tmp_path / "nope.txt"))
    assert missing.status == FAIL and "does not exist" in missing.found
    (tmp_path / "empty.txt").write_text("")
    empty = outcome(r.file_written(tmp_path / "empty.txt"))
    assert empty.status == FAIL and "is empty" in empty.found
    assert outcome(r.file_written(tmp_path / "empty.txt", 0)).status == PASS      # an empty file asked for


def test_a_picture_whose_bytes_are_not_its_format_fails(tmp_path):
    fake = tmp_path / "image.png"
    fake.write_text('{"error": "out of memory"}')
    failed = outcome(r.file_written(fake, mime=True))
    assert failed.status == FAIL and "not a PNG file" in failed.found
    real = tmp_path / "real.png"
    real.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(40))
    assert outcome(r.file_written(real, mime=True)).status == PASS
    unknown_suffix = tmp_path / "data.xyz"
    unknown_suffix.write_text("anything")
    assert outcome(r.file_written(unknown_suffix, mime=True)).status == PASS     # no signature known: not judged


def test_a_sound_or_a_video_of_zero_seconds_fails(tmp_path):
    assert outcome(r.file_written(wav(tmp_path / "ok.wav", 8000), mime=True, media=True)).status == PASS
    silent = outcome(r.file_written(wav(tmp_path / "zero.wav", 0), mime=True, media=True))
    assert silent.status == FAIL and "lasts 0 seconds" in silent.found
    assert outcome(r.file_written(mp4(tmp_path / "clip.mp4", 3), mime=True, media=True)).status == PASS
    zero = outcome(r.file_written(mp4(tmp_path / "zero.mp4", 0), mime=True, media=True))
    assert zero.status == FAIL and "0 seconds" in zero.found
    cut = tmp_path / "cut.mp4"                          # written until the data, the index never came
    cut.write_bytes(struct.pack(">I4s4sI", 16, b"ftyp", b"isom", 0) + struct.pack(">I4s", 16, b"mdat") + bytes(8))
    assert outcome(r.file_written(cut, mime=True, media=True)).status == FAIL


def test_an_edit_that_is_not_in_the_file_fails(tmp_path):
    path = tmp_path / "app.py"
    path.write_text("def main():\n    return 42\n")
    landed = r.edit_landed(path, "def main():\n    return 1\n", "def main():\n    return 42\n")
    assert landed.expect["contains"] == "return 42" and outcome(landed).status == PASS
    path.write_text("def main():\n    return 1\n")       # put back by something else before the check
    failed = outcome(landed)
    assert failed.status == FAIL and "does not hold the new text" in failed.found


def test_deleted_and_created_folders(tmp_path):
    gone, kept = tmp_path / "gone.txt", tmp_path / "kept.txt"
    kept.write_text("x")
    assert outcome(r.file_deleted(gone)).status == PASS
    assert outcome(r.file_deleted(kept)).status == FAIL
    assert outcome(r.dir_created(tmp_path)).status == PASS
    assert "is a file" in outcome(r.dir_created(kept)).found


# --------------------------------------------------------------------------- #
# Processes, services, local pages
# --------------------------------------------------------------------------- #

def test_a_background_process_alive_passes_and_one_that_ended_fails_with_its_log(tmp_path):
    alive = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        assert outcome(r.process_running(alive.pid, settle_s=0.05)).status == PASS
    finally:
        alive.kill()
        alive.wait()
    log = tmp_path / "server.log"
    log.write_text("Traceback ...\nOSError: [Errno 98] Address already in use\n")
    ended = subprocess.Popen([sys.executable, "-c", "pass"])
    ended.wait()
    failed = outcome(r.process_running(ended.pid, settle_s=0.0, log=log))
    assert failed.status == FAIL and "not running any more" in failed.found and "Address already in use" in failed.found


def _systemctl(monkeypatch, state, started_s, code=0):
    monkeypatch.setattr(probes.shutil, "which", lambda name: "/bin/systemctl")
    out = f"ActiveState={state}\nExecMainStartTimestampMonotonic={int(started_s * 1e6)}\nActiveEnterTimestampMonotonic=0\n"
    monkeypatch.setattr(probes.subprocess, "run", lambda argv, **kw: SimpleNamespace(returncode=code, stdout=out))


def test_a_service_restarted_after_the_command_passes(monkeypatch):
    _systemctl(monkeypatch, "active", 200.0)
    assert outcome(r.service_restarted("web", 150.0, user=True)).status == PASS


def test_a_service_running_since_before_the_command_was_not_restarted(monkeypatch):
    _systemctl(monkeypatch, "active", 100.0)
    failed = outcome(r.service_restarted("web", 150.0))
    assert failed.status == FAIL and "not restarted" in failed.found


def test_a_failed_service_fails_and_no_systemctl_is_not_verified(monkeypatch):
    _systemctl(monkeypatch, "failed", 200.0)
    assert "is failed" in outcome(r.service_restarted("web", 150.0)).found
    _systemctl(monkeypatch, "activating", 200.0)
    assert outcome(r.service_restarted("web", 150.0)).status == UNKNOWN
    monkeypatch.setattr(probes.shutil, "which", lambda name: None)
    assert outcome(r.service_restarted("web", 150.0)).status == UNKNOWN


class _Ok(BaseHTTPRequestHandler):
    def do_HEAD(self):
        self.send_response(200)
        self.end_headers()

    def log_message(self, *args):
        pass


def test_a_local_page_that_answers_passes_and_a_closed_port_fails():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert outcome(r.http_ok(f"http://127.0.0.1:{port}/")).status == PASS
    finally:
        server.shutdown()
        server.server_close()
    assert outcome(r.http_ok(f"http://127.0.0.1:{port}/")).status == FAIL


def test_an_address_off_this_computer_is_never_probed():
    found = outcome(r.http_ok("http://example.com/"))
    assert found.status == UNKNOWN and "never probed" in found.found


# --------------------------------------------------------------------------- #
# Stores and channels
# --------------------------------------------------------------------------- #

def test_calendar_and_task_lookups():
    events, tasks = {"e1": {"id": "e1"}}, {"t1": {"id": "t1"}}
    context = SimpleNamespace(services=SimpleNamespace(calendar=SimpleNamespace(get_event=events.get),
                                                       scheduler=SimpleNamespace(tasks=SimpleNamespace(get=tasks.get))))
    assert outcome(r.calendar_event("e1"), context).status == PASS
    assert "no appointment e2" in outcome(r.calendar_event("e2"), context).found
    assert outcome(r.calendar_event("e2", present=False), context).status == PASS
    assert "still there" in outcome(r.calendar_event("e1", present=False), context).found
    assert outcome(r.scheduled_task("t1"), context).status == PASS
    assert outcome(r.scheduled_task("t9"), context).status == FAIL
    assert outcome(r.calendar_event("e1")).status == UNKNOWN          # no store: not verified


def test_an_artifact_version_is_read_back(monkeypatch):
    from engine.assistant.artifacts.store import ArtifactError
    from engine.tools.artifacts import common

    records = {"a1": {"id": "a1", "current_version": 3}}

    def get(artifact_id, viewer):
        if artifact_id not in records:
            raise ArtifactError("not found")
        return records[artifact_id]

    monkeypatch.setattr(common, "service_of", lambda context: SimpleNamespace(get=get))
    monkeypatch.setattr(common, "viewer_of", lambda context: None)
    assert outcome(r.artifact_published("a1", 3)).status == PASS
    assert "version 3, not 4" in outcome(r.artifact_published("a1", 4)).found
    assert "not in the store" in outcome(r.artifact_published("zz", 1)).found


def test_a_message_with_refused_recipients_fails():
    assert outcome(r.message_sent("email", ["a@x.org"], refused={})).status == PASS
    failed = outcome(r.message_sent("email", ["a@x.org", "b@x.org"], refused={"b@x.org": (550, b"no such user")}))
    assert failed.status == FAIL and "b@x.org" in failed.found and "550" in failed.found
    assert outcome(r.message_sent("telegram", ["owner"], message_id="")).status == FAIL
    assert outcome(r.message_sent("telegram", ["owner"], message_id="812")).status == PASS


def test_a_setting_is_read_back_from_yaml_and_json(tmp_path):
    yaml_file = tmp_path / "settings.local.yaml"
    yaml_file.write_text("agent:\n  verified_results: true\n")
    assert outcome(r.setting_saved(yaml_file, "agent.verified_results", True)).status == PASS
    assert "has agent.verified_results = True" in outcome(r.setting_saved(yaml_file, "agent.verified_results", False)).found
    assert "has no agent.missing" in outcome(r.setting_saved(yaml_file, "agent.missing", 1)).found
    json_file = tmp_path / "prefs.json"
    json_file.write_text(json.dumps({"theme": {"name": "dark"}}))
    assert outcome(r.setting_saved(json_file, "theme.name", "dark")).status == PASS


# --------------------------------------------------------------------------- #
# Git (a local bare remote: no network)
# --------------------------------------------------------------------------- #

def _git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True,
                   env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
                        "GIT_COMMITTER_EMAIL": "t@t", "PATH": "/usr/bin:/bin", "HOME": str(folder)})
    return subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()


def test_a_push_that_landed_passes_and_one_that_did_not_fails(tmp_path):
    remote, work = tmp_path / "remote.git", tmp_path / "work"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(work)], check=True)
    _git(work, "remote", "add", "origin", str(remote))
    first = _git(work, "commit", "-q", "--allow-empty", "-m", "one")
    _git(work, "push", "-q", "origin", "main")
    assert outcome(r.git_pushed(work, "origin", "main", first)).status == PASS
    second = _git(work, "commit", "-q", "--allow-empty", "-m", "two")      # committed, never pushed
    failed = outcome(r.git_pushed(work, "origin", "main", second))
    assert failed.status == FAIL and first[:10] in failed.found
    assert "no branch feature" in outcome(r.git_pushed(work, "origin", "feature", second)).found
    assert outcome(r.git_pushed(work, "nowhere", "main", second)).status == UNKNOWN
    assert outcome(r.git_committed(work, second[:7])).status == PASS
    assert outcome(r.git_committed(work, first[:7])).status == FAIL


# --------------------------------------------------------------------------- #
# Bounded in time, never deciding when broken
# --------------------------------------------------------------------------- #

def test_a_probe_that_does_not_answer_in_time_is_not_verified(monkeypatch):
    async def slow(receipt, context):
        await asyncio.sleep(5)
        return PASS, ""

    def stuck(receipt, context):
        time.sleep(0.5)
        return PASS, ""

    monkeypatch.setitem(probes.PROBES, "slow", (slow, "async"))
    monkeypatch.setitem(probes.PROBES, "stuck", (stuck, "thread"))
    started = time.perf_counter()
    found = asyncio.run(probes.verify([r.Receipt("slow", "x"), r.Receipt("stuck", "y")], CONTEXT, timeout=0.1))
    assert time.perf_counter() - started < 1.0
    assert [item.status for item in found] == [UNKNOWN, UNKNOWN] and "no answer within 0.1 s" in found[0].found


def test_a_broken_probe_is_not_verified_and_an_unknown_kind_is_skipped(monkeypatch):
    def broken(receipt, context):
        raise RuntimeError("store closed")

    monkeypatch.setitem(probes.PROBES, "broken", (broken, "inline"))
    found = asyncio.run(probes.verify([r.Receipt("broken", "x"), r.Receipt("no_such_kind", "y")], CONTEXT))
    assert len(found) == 1 and found[0].status == UNKNOWN and "store closed" in found[0].found


def test_media_file_receipts_only_for_the_media_declaration(tmp_path):
    files = [tmp_path / "a.png"]
    assert r.file_receipts(r.MEDIA, files)[0].expect == {"min_bytes": 1, "mime": True, "media": True}
    assert r.file_receipts("", files) == [] and r.file_receipts("other", files) == []


@pytest.mark.parametrize("suffix", sorted(probes.MAGIC))
def test_every_signature_accepts_its_own_bytes(tmp_path, suffix):
    alternative = probes.MAGIC[suffix][0]
    data = bytearray(64)
    for offset, sign in alternative:
        data[offset:offset + len(sign)] = sign
    path = tmp_path / f"f{suffix}"
    path.write_bytes(bytes(data))
    assert probes._format_problem(path, bytes(data)) == ""
