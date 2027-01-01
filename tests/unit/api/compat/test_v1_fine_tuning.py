"""
Proposal item 07: /v1/files and /v1/fine_tuning/jobs against OpenAI's shapes (API spec 2.3.0), through the real engine
with the fine-tuning fakes of test_ml_train_lora.py (an 8 GB GPU, a complete training environment, no process ever
started). The job's run is the Training page's own: started by finetune_run start, queued behind a busy GPU, listed
by /api/training/state; its status, events, checkpoints and result file are read from the run folder's files.
"""

from __future__ import annotations

import json
import os
import shlex
import time
from types import SimpleNamespace

import pytest

from engine.api.compat import fine_tuning_store as store
from engine.domains.science.mlresearch.training import page_catalog, run_queue, run_record
from engine.domains.science.mlresearch.training import run_files as files
from tests.unit.api.test_web_contracts_owner_devices import _client
from tests.unit.domains.science.mlresearch.test_ml_train_lora import folders, lora  # noqa: F401

JSON = {"content-type": "application/json"}           # what the openai SDK sends with every request
CHAT = [{"messages": [{"role": "system", "content": "Be brief."}, {"role": "user", "content": f"Question {i}?"},
                      {"role": "assistant", "content": f"Answer {i}."}]} for i in range(12)]


def jsonl(rows) -> bytes:
    return ("\n".join(json.dumps(row) for row in rows) + "\n").encode("utf-8")


@pytest.fixture
def api(isolated_settings, lora, folders, monkeypatch, tmp_path):  # noqa: F811
    started = []
    models = tmp_path / "models"
    models.mkdir()
    base, _data = folders
    (models / "tiny").symlink_to(base, target_is_directory=True)
    monkeypatch.setattr(page_catalog, "model_roots", lambda settings: [models])
    monkeypatch.setattr("engine.domains.science.mlresearch.training.lease_keeper.keep_lease",
                        lambda services, run_dir, alive: None)
    with _client() as client:
        async def start_background(conversation, name, command, cwd, log_dir, plan=None):
            started.append({"name": name, "command": command})
            return SimpleNamespace(process=SimpleNamespace(pid=4242, returncode=None), log_path=log_dir / f"{name}.log")

        monkeypatch.setattr(client.app.state.services.shells, "start_background", start_background)
        yield SimpleNamespace(client=client, started=started, settings=isolated_settings,
                              runs=run_record.runs_root(isolated_settings))
    run_queue._worker = None


def upload(api, rows=CHAT, name="train.jsonl"):
    return api.client.post("/v1/files", data={"purpose": "fine-tune"}, files={"file": (name, jsonl(rows))})


def wait_status(api, job_id, *not_these, seconds=20.0):
    deadline = time.monotonic() + seconds
    while True:
        job = api.client.get(f"/v1/fine_tuning/jobs/{job_id}").json()
        if job["status"] not in not_these or time.monotonic() > deadline:
            return job
        time.sleep(0.05)


def created_job(api, **body):
    file_id = upload(api).json()["id"]
    answer = api.client.post("/v1/fine_tuning/jobs", json={"model": "tiny", "training_file": file_id, **body})
    assert answer.status_code == 200, answer.text
    return answer.json()


# --------------------------------------------------------------------------- #
# /v1/files
# --------------------------------------------------------------------------- #

def test_a_training_file_is_checked_kept_listed_read_and_deleted_into_the_trash(api):
    answer = upload(api)
    assert answer.status_code == 200, answer.text
    item = answer.json()
    assert item["object"] == "file" and item["id"].startswith("file-") and item["purpose"] == "fine-tune"
    assert item["status"] == "processed" and item["bytes"] == len(jsonl(CHAT)) and item["filename"] == "train.jsonl"
    assert item["carlegid"]["examples"] == 12 and len(item["carlegid"]["sha256"]) == 64
    listed = api.client.get("/v1/files", params={"purpose": "fine-tune"}).json()
    assert listed["object"] == "list" and [f["id"] for f in listed["data"]] == [item["id"]]
    assert listed["has_more"] is False
    assert api.client.get(f"/v1/files/{item['id']}").json()["id"] == item["id"]
    assert api.client.get(f"/v1/files/{item['id']}/content").content == jsonl(CHAT)
    gone = api.client.delete(f"/v1/files/{item['id']}", headers=JSON).json()
    assert gone == {"id": item["id"], "object": "file", "deleted": True}
    assert api.client.get(f"/v1/files/{item['id']}").status_code == 404
    assert api.client.get("/v1/files").json()["data"] == []
    trash = api.client.get("/api/trash").json()["entries"]
    assert any(item["id"] in json.dumps(entry) for entry in trash)              # recoverable, never removed


def test_a_bad_file_is_refused_at_once_with_its_lines(api):
    rows = [CHAT[0], {"prompt": "x"}, {"input": {}, "preferred_output": [], "non_preferred_output": []},
            {"messages": [{"role": "user", "content": [{"type": "image_url", "image_url": {"url": "x"}}]}]},
            {"messages": [{"role": "user", "content": "q"}, {"role": "assistant", "content": "a", "weight": 0}]},
            {"messages": [{"role": "assistant", "content": "a"}, {"role": "user", "content": "q"}]}]
    answer = upload(api, rows)
    assert answer.status_code == 400
    body = answer.json()["error"]
    assert body["code"] == "invalid_file_format" and body["param"] == "file"
    for expected in ("line 2: no \"messages\"", "line 3: preference pairs (DPO) are on hold", "line 4: message 0",
                     "vision fine-tuning is on hold", "line 5: message 1: weight 0", "line 6: role order"):
        assert expected in body["message"], expected
    assert api.client.get("/v1/files").json()["data"] == []                     # nothing kept
    wrong = api.client.post("/v1/files", data={"purpose": "assistants"}, files={"file": ("a.jsonl", b"{}")})
    assert wrong.status_code == 400 and wrong.json()["error"]["param"] == "purpose"


def test_developer_roles_and_text_parts_are_accepted(api):
    rows = [{"messages": [{"role": "developer", "content": "Be brief."},
                          {"role": "user", "content": [{"type": "text", "text": "Hi"}]},
                          {"role": "assistant", "content": "Hello."}]}]
    assert upload(api, rows).status_code == 200


# --------------------------------------------------------------------------- #
# /v1/fine_tuning/jobs
# --------------------------------------------------------------------------- #

def test_a_job_imports_its_file_then_starts_the_training_pages_own_run(api):
    job = created_job(api, suffix="brief", seed=7, metadata={"team": "me"},
                      hyperparameters={"n_epochs": 3, "learning_rate_multiplier": 0.5})
    assert job["object"] == "fine_tuning.job" and job["id"].startswith("ftjob-")
    assert job["status"] == "validating_files" and job["model"] == "tiny" and job["seed"] == 7
    assert job["user_provided_suffix"] == "brief" and job["metadata"] == {"team": "me"}
    assert job["hyperparameters"] == {"n_epochs": 3, "batch_size": "auto", "learning_rate_multiplier": 0.5}
    assert job["method"]["type"] == "supervised" and job["fine_tuned_model"] is None
    running = wait_status(api, job["id"], "validating_files")
    assert running["status"] == "running", running
    assert len(api.started) == 1 and "--train" in api.started[0]["command"]
    command = shlex.split(api.started[0]["command"])
    assert command[command.index("--epochs") + 1] == "3" and command[command.index("--seed") + 1] == "7"
    assert json.loads(command[command.index("--hyper") + 1])["learning_rate"] == pytest.approx(1e-4)
    data = command[command.index("--data") + 1]
    assert os.path.basename(data) == f"api-{job['id']}"
    for name in ("train.jsonl", "DATASET_CARD.md", "manifest.json", "sample_read.json", "consents.jsonl"):
        assert os.path.isfile(os.path.join(data, name)), name
    handle = running["carlegid"]["run"]
    assert handle.startswith(f"ft-{job['id'][6:18]}-")
    files.write_json(api.runs / handle / files.HOST, {"pid": os.getpid()})       # its supervisor is alive
    state = api.client.get("/api/training/state").json()
    assert [row["handle"] for row in state["runs"]] == [handle]                  # one set of runs
    events = api.client.get(f"/v1/fine_tuning/jobs/{job['id']}/events").json()
    messages = [event["message"] for event in events["data"]]
    assert messages[0].startswith("Fine-tuning started") and any(m.startswith("Files validated: 12 training") for m in messages)
    assert messages[-1].startswith("Created fine-tuning job")
    assert all(event["object"] == "fine_tuning.job.event" for event in events["data"])
    listed = api.client.get("/v1/fine_tuning/jobs", params={"metadata[team]": "me"}).json()
    assert [item["id"] for item in listed["data"]] == [job["id"]]
    assert api.client.get("/v1/fine_tuning/jobs", params={"metadata[team]": "other"}).json()["data"] == []


def test_a_job_while_the_gpu_is_busy_queues_and_cancels_out_of_the_queue(api):
    # The supervisor's PID first: a run.json "running" without its host.json is an interrupted run, and the engine's
    # start-up check (offer_resumable -> mark_interrupted, late on a loaded machine) marked it resumable in between.
    files.write_json(api.runs / "busy-1" / files.HOST, {"pid": os.getpid()})
    files.write_json(api.runs / "busy-1" / files.RUN, {"status": files.RUNNING})
    job = created_job(api)
    queued = wait_status(api, job["id"], "validating_files")
    assert queued["status"] == "queued" and api.started == []
    root = run_record.training_root(api.settings)
    assert len(run_queue.pending(run_queue.entries(root))) == 1
    cancelled = api.client.post(f"/v1/fine_tuning/jobs/{job['id']}/cancel", json={}).json()
    assert cancelled["status"] == "cancelled" and cancelled["finished_at"]
    assert run_queue.entries(root) == []
    again = api.client.post(f"/v1/fine_tuning/jobs/{job['id']}/cancel", json={})
    assert again.status_code == 400 and again.json()["error"]["code"] == "invalid_job_state"


def test_metrics_events_checkpoints_pause_resume_and_the_result_file(api):
    job = created_job(api)
    running = wait_status(api, job["id"], "validating_files")
    run_dir = api.runs / running["carlegid"]["run"]
    history = [{"step": 1, "loss": 2.5, "learning_rate": 1e-4, "grad_norm": 0.9, "epoch": 0.5},
               {"step": 2, "loss": 2.0, "learning_rate": 9e-5, "grad_norm": 0.8, "epoch": 1.0},
               {"step": 2, "eval_loss": 2.2, "epoch": 1.0}]
    files.write_json(run_dir / files.CHECKPOINTS / "checkpoint-2" / "trainer_state.json", {"log_history": history})
    files.write_json(run_dir / files.PROGRESS, {"step": 3, "loss": 1.8, "tokens": 900, "train_wall_s": 300.0})
    # 100 s a step: the logged steps come after the lifecycle events however slow this machine is
    events = api.client.get(f"/v1/fine_tuning/jobs/{job['id']}/events", params={"limit": 3}).json()
    metrics = [event for event in events["data"] if event["type"] == "metrics"]
    assert [event["data"]["step"] for event in metrics] == [3, 2, 1] and events["has_more"] is True
    assert metrics[1]["data"]["train_loss"] == 2.0 and metrics[1]["data"]["valid_loss"] == 2.2
    after = api.client.get(f"/v1/fine_tuning/jobs/{job['id']}/events",
                           params={"after": events["data"][-1]["id"]}).json()["data"]
    assert after and not {e["id"] for e in after} & {e["id"] for e in events["data"]}
    checkpoints = api.client.get(f"/v1/fine_tuning/jobs/{job['id']}/checkpoints").json()["data"]
    assert [c["step_number"] for c in checkpoints] == [2]
    assert checkpoints[0]["metrics"]["train_loss"] == 2.0 and checkpoints[0]["metrics"]["valid_loss"] == 2.2
    assert checkpoints[0]["object"] == "fine_tuning.job.checkpoint" and checkpoints[0]["fine_tuning_job_id"] == job["id"]
    files.write_json(run_dir / files.HOST, {"pid": os.getpid()})
    files.update_json(run_dir / files.RUN, status=files.RUNNING)
    paused = api.client.post(f"/v1/fine_tuning/jobs/{job['id']}/pause", json={}).json()
    assert (run_dir / files.STOP_REQUEST).is_file() and paused["status"] == "running"     # stops at a checkpoint
    files.update_json(run_dir / files.RUN, status=files.STOPPED, reason="stopped by the owner")
    assert api.client.get(f"/v1/fine_tuning/jobs/{job['id']}").json()["status"] == "paused"
    (run_dir / files.HOST).unlink()
    files.write_json(run_dir / files.PLAN, {"python": "/env/bin/python", "limits": {}})
    resumed = api.client.post(f"/v1/fine_tuning/jobs/{job['id']}/resume", json={})
    assert resumed.status_code == 200, resumed.text
    assert len(api.started) == 2
    files.update_json(run_dir / files.RUN, status=files.FINISHED, reason="")
    done = api.client.get(f"/v1/fine_tuning/jobs/{job['id']}").json()
    assert done["status"] == "succeeded" and done["finished_at"] and done["fine_tuned_model"] is None
    assert done["carlegid"]["adapter_model"] == f"ft:tiny:carlegid:{job['id']}"
    [result] = done["result_files"]
    csv = api.client.get(f"/v1/files/{result}/content").text.splitlines()
    assert csv[0] == "step,train_loss,train_accuracy,valid_loss,valid_mean_token_accuracy"
    assert csv[1:] == ["1,2.5,,,", "2,2,,2.2,"]
    files.write_json(run_dir / "export" / "export.json", {"status": "finished", "name": "tiny-brief", "updated": 1})
    assert api.client.get(f"/v1/fine_tuning/jobs/{job['id']}").json()["fine_tuned_model"] == "tiny-brief"


def test_requests_that_cannot_run_are_refused_in_the_openai_shape(api):
    file_id = upload(api).json()["id"]
    cases = [({"training_file": file_id}, 400, "model"),
             ({"model": "nowhere", "training_file": file_id}, 404, "model"),
             ({"model": "tiny", "training_file": "file-unknown"}, 404, "training_file"),
             ({"model": "tiny"}, 400, "training_file"),
             ({"model": "tiny", "training_file": file_id, "method": {"type": "dpo"}}, 400, None),
             ({"model": "tiny", "training_file": file_id, "hyperparameters": {"n_epochs": 0}}, 400, None),
             ({"model": "tiny", "training_file": file_id, "hyperparameters": {"beta": 1}}, 400, None),
             ({"model": "tiny", "training_file": file_id, "suffix": "no spaces"}, 400, "suffix"),
             ({"model": "tiny", "training_file": file_id, "integrations": [{"type": "wandb"}]}, 400, "integrations"),
             ({"model": "ft:tiny:x:ftjob-1", "training_file": file_id}, 404, "model")]
    for body, status, param in cases:
        answer = api.client.post("/v1/fine_tuning/jobs", json=body)
        assert answer.status_code == status, (body, answer.text)
        error = answer.json()["error"]
        assert set(error) == {"message", "type", "param", "code"}
        if param:
            assert error["param"] == param, body
    assert api.client.get("/v1/fine_tuning/jobs").json()["data"] == []
    assert api.client.get("/v1/fine_tuning/jobs/ftjob-nope").status_code == 404


def test_an_import_cut_by_a_restart_is_done_again_at_the_next_read(api):
    job = created_job(api)
    wait_status(api, job["id"], "validating_files")
    base = store.root(api.settings)
    fresh = {**store.get_job(base, None, job["id"]), "id": "ftjob-000000000000000000000000",
             "run_name": "ft-000000000000", "phase": "validating_files", "run": None}
    fresh["args"] = {**fresh["args"], "name": "ft-000000000000"}
    store.add_job(base, fresh)
    files.update_json(api.runs / store.get_job(base, None, job["id"])["run"] / files.RUN, status=files.FINISHED)
    restarted = wait_status(api, fresh["id"], "validating_files")
    assert restarted["status"] == "running" and len(api.started) == 2


def test_a_network_client_is_refused(isolated_settings):
    from fastapi.testclient import TestClient

    from engine.main import create_app

    with TestClient(create_app(), client=("192.168.1.20", 50000)) as client:
        assert client.get("/v1/fine_tuning/jobs").status_code in (401, 403)
        assert client.post("/v1/files", data={"purpose": "fine-tune"},
                           files={"file": ("a.jsonl", jsonl(CHAT))}).status_code in (401, 403)
