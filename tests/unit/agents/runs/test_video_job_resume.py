"""
Video jobs that survive a crash (engine/api/routes/files/videos.py, engine/agents/runs/turn_journal.py):

  - the journal keeps the request of a job and the steps already done; after a restart the interrupted job is
    resumable and the chat's interrupted info says how far it got (job_details: done / total);
  - POST /api/videos/jobs/{id}/resume continues an extension from its first missing step: the steps already done
    are not generated again, the chain starts from the last finished file;
  - a job that ends (done or failed) leaves a notification (the bell, and the push devices when enabled);
  - a job without a recorded request (an older engine) is reported but cannot be resumed.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from engine.agents.runs import turn_journal as tj
from engine.api.routes.files import videos as routes_videos

LOCAL = ("127.0.0.1", 50000)


@pytest.fixture()
def api(isolated_settings, monkeypatch):
    from engine.main import create_app

    monkeypatch.setattr(routes_videos, "ffmpeg_available", lambda: True)
    application = create_app()
    with TestClient(application, client=LOCAL) as client:
        client.services = application.state.services
        client.runner = application.state.chat_runner
        yield client


def video_in_chat(services, tmp_path: Path) -> tuple[dict, dict]:
    conversation = services.conversations.create_conversation(title="Beach clip")
    clip = tmp_path / "beach.mp4"
    clip.write_bytes(b"\x00\x00\x00\x18ftypmp42")
    source = services.files.register(conversation["id"], clip, origin="upload")
    assert source["kind"] == "video"
    return conversation, source


def wait_job(api, job_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = api.get(f"/api/videos/jobs/{job_id}").json()
        if job["state"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("the job did not finish")


def fake_chain(calls: list, outputs_dir: Path):
    async def chain(context, source, prompts, length=None, on_step=None, first_index=1, total=None):
        calls.append({"source": Path(source).name, "prompts": list(prompts), "first_index": first_index, "total": total})
        produced = []
        for index, _ in enumerate(prompts, first_index):
            output = outputs_dir / f"step{index}.mp4"
            output.write_bytes(b"video")
            produced.append(output)
            if on_step:
                on_step(output)
        return produced
    return chain


async def no_soundtrack(context, video, options, default_mood=""):
    return [], ""


async def same_prompt(services, text):
    return f"EN: {text}"


def test_the_journal_keeps_the_request_and_the_steps_done(services):
    from engine.agents.chat.runner import ChatRunner

    runner = ChatRunner(services)
    conversation = services.conversations.create_conversation()
    spec = {"file_id": "f1", "instructions": ["a", "b", "c"], "prompts": ["A", "B", "C"], "audio": "none"}
    runner.journal.record_job("job-x", conversation["id"], None, "extend", spec)
    runner.journal.job_progress("job-x", ["/tmp/step1.mp4"])
    runner.journal.record_job("job-old", conversation["id"], None, "audio")          # an older engine: no request
    tj.recover_interrupted_work(services, runner.journal)
    info = runner.journal.interrupted(conversation["id"])
    assert info["jobs"] == ["extend", "audio"]                                      # unchanged for older clients
    details = {item["id"]: item for item in info["job_details"]}
    assert details["job-x"] == {"id": "job-x", "kind": "extend", "resumable": True, "done": 1, "total": 3}
    assert details["job-old"]["resumable"] is False
    job = runner.journal.interrupted_job("job-x", None)
    assert job["spec"]["prompts"] == ["A", "B", "C"] and job["done"] == ["/tmp/step1.mp4"]
    assert runner.journal.interrupted_job("job-x", "someone-else") is None             # only the owner resumes it


def test_an_extension_resumes_from_its_first_missing_step(api, tmp_path, monkeypatch):
    services = api.services
    conversation, source = video_in_chat(services, tmp_path)
    outputs = tmp_path / "out"
    outputs.mkdir()
    calls: list = []
    monkeypatch.setattr(routes_videos, "extend_video_chain", fake_chain(calls, outputs))
    monkeypatch.setattr(routes_videos, "soundtrack_for_result", no_soundtrack)
    monkeypatch.setattr(routes_videos, "english_prompt", same_prompt)

    # A run that "crashed" after step 1 of 3: the journal holds its request and the file of step 1
    done = outputs / "step1.mp4"
    done.write_bytes(b"video")
    spec = {"file_id": source["id"], "instructions": ["waves", "sunset", "night"], "prompts": ["EN: waves", "EN: sunset", "EN: night"],
            "audio": "none", "narration_text": "", "audio_style": ""}
    journal = services.turn_journal
    journal.record_job("job-crashed", conversation["id"], None, "extend", spec)
    journal.job_progress("job-crashed", [str(done)])
    tj.recover_interrupted_work(services, journal)
    info = api.get(f"/api/chat/{conversation['id']}/interrupted").json()["interrupted"]
    assert info["job_details"][0]["done"] == 1 and info["job_details"][0]["resumable"] is True

    started = api.post("/api/videos/jobs/job-crashed/resume")
    assert started.status_code == 200, started.text
    job = wait_job(api, "job-crashed")
    assert job["state"] == "done", job
    # Steps 2 and 3 only, starting from the file of step 1; numbered 2 and 3 of 3
    assert calls == [{"source": "step1.mp4", "prompts": ["EN: sunset", "EN: night"], "first_index": 2, "total": 3}]
    last = services.conversations.list_messages(conversation["id"])[-1]
    assert [Path(a["path"]).name for a in last["attachments"]] == ["step1.mp4", "step2.mp4", "step3.mp4"]
    assert journal.interrupted(conversation["id"]) is None                          # resumed: no longer interrupted
    titles = [n["title"] for n in services.scheduler.tasks.notifications(None)]
    assert any("Video ready" in title and "Beach clip" in title for title in titles)
    assert api.post("/api/videos/jobs/job-crashed/resume").status_code == 404        # nothing left to resume


def test_new_jobs_journal_each_step_and_notify_a_failure(api, tmp_path, monkeypatch):
    services = api.services
    conversation, source = video_in_chat(services, tmp_path)
    seen: list = []

    async def failing_chain(context, source_path, prompts, length=None, on_step=None, first_index=1, total=None):
        step = tmp_path / "first.mp4"
        step.write_bytes(b"video")
        on_step(step)
        # the progress is in the journal before the failure
        seen.append(services.database.query("SELECT options FROM turn_journal WHERE kind = 'job'")[0]["options"])
        raise RuntimeError("ComfyUI stopped")

    monkeypatch.setattr(routes_videos, "extend_video_chain", failing_chain)
    monkeypatch.setattr(routes_videos, "english_prompt", same_prompt)
    started = api.post("/api/videos/extend", json={"file_id": source["id"], "prompts": ["waves", "sunset"]}).json()
    job = wait_job(api, started["id"])
    assert job["state"] == "error" and "ComfyUI stopped" in job["error"]
    assert '"prompts": ["EN: waves", "EN: sunset"]' in seen[0] and "first.mp4" in seen[0]
    titles = [n["title"] for n in services.scheduler.tasks.notifications(None)]
    assert any("Video processing failed" in title for title in titles)


def test_an_extension_that_failed_after_a_step_resumes_from_the_next_one(api, tmp_path, monkeypatch):
    """ComfyUI killed (or out of memory) in step 2 of 2: step 1 is never generated again, the card offers the rest."""
    services = api.services
    conversation, source = video_in_chat(services, tmp_path)
    outputs = tmp_path / "out"
    outputs.mkdir()

    async def dies_in_step_two(context, source_path, prompts, length=None, on_step=None, first_index=1, total=None):
        step = outputs / "step1.mp4"
        step.write_bytes(b"video")
        on_step(step)
        raise RuntimeError("ComfyUI stopped during the generation")

    monkeypatch.setattr(routes_videos, "extend_video_chain", dies_in_step_two)
    monkeypatch.setattr(routes_videos, "soundtrack_for_result", no_soundtrack)
    monkeypatch.setattr(routes_videos, "english_prompt", same_prompt)
    started = api.post("/api/videos/extend", json={"file_id": source["id"], "prompts": ["waves", "sunset"]}).json()
    assert wait_job(api, started["id"])["state"] == "error"
    info = api.get(f"/api/chat/{conversation['id']}/interrupted").json()["interrupted"]
    assert info["reason"] == "failed" and "ComfyUI stopped" in info["error"]
    assert info["job_details"] == [{"id": started["id"], "kind": "extend", "resumable": True, "done": 1, "total": 2}]

    calls: list = []
    monkeypatch.setattr(routes_videos, "extend_video_chain", fake_chain(calls, outputs))
    assert api.post(f"/api/videos/jobs/{started['id']}/resume").status_code == 200
    assert wait_job(api, started["id"])["state"] == "done"
    assert calls == [{"source": "step1.mp4", "prompts": ["EN: sunset"], "first_index": 2, "total": 2}]
    assert services.turn_journal.interrupted(conversation["id"]) is None


def test_a_job_that_failed_before_any_step_is_not_kept(api, tmp_path, monkeypatch):
    services = api.services
    conversation, source = video_in_chat(services, tmp_path)

    async def dies_at_once(context, source_path, prompts, length=None, on_step=None, first_index=1, total=None):
        raise RuntimeError("ComfyUI stopped during the generation")

    monkeypatch.setattr(routes_videos, "extend_video_chain", dies_at_once)
    monkeypatch.setattr(routes_videos, "english_prompt", same_prompt)
    started = api.post("/api/videos/extend", json={"file_id": source["id"], "prompts": ["waves"]}).json()
    assert wait_job(api, started["id"])["state"] == "error"
    assert services.turn_journal.interrupted(conversation["id"]) is None             # nothing done: start it again


def test_a_job_without_its_request_cannot_be_resumed(api, tmp_path):
    services = api.services
    conversation, _ = video_in_chat(services, tmp_path)
    services.turn_journal.record_job("job-legacy", conversation["id"], None, "extend")
    tj.recover_interrupted_work(services, services.turn_journal)
    response = api.post("/api/videos/jobs/job-legacy/resume")
    assert response.status_code == 409 and "cannot be resumed" in response.json()["detail"]
