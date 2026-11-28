"""
S3: "tonight" maps onto the engine's nightly batch jobs (carlegid_sdk/nightly.py). Through the real engine API: tonight()
and for_each_file(when="tonight") create the job, the handle reads its state and files, cancels, retries and deletes it;
the body is checked before the engine is asked ({path} read as "the document", an empty custom prompt refused).
"""

from __future__ import annotations

import asyncio

import pytest

from tests.clients.test_sdk_own_tools import engine  # noqa: F401  (the real engine over a TestClient)

from carlegid_sdk import NightlyJob, for_each_file, tonight
from carlegid_sdk.nightly import instruction_of, job_body


def _folder(tmp_path):
    folder = tmp_path / "invoices"
    folder.mkdir()
    for name in ("a.txt", "b.txt", "skip.md"):
        (folder / name).write_text(f"Invoice {name}: total 12.50 EUR", encoding="utf-8")
    return folder


def test_the_body_is_checked_before_the_engine_is_asked(tmp_path):
    body = job_body(tmp_path, "*.txt", "Summarise {name} in one line", output_folder=tmp_path / "out")
    assert body["instruction"] == "Summarise the document in one line" and body["preset"] == "custom"
    assert body["output_mode"] == "folder" and body["output_folder"].endswith("out")
    assert job_body(tmp_path, "", "", preset="summarize")["pattern"] == "*"
    with pytest.raises(ValueError, match="needs a prompt"):
        job_body(tmp_path, "*", "  ")
    with pytest.raises(ValueError, match="preset"):
        job_body(tmp_path, "*", "x", preset="nightly")
    assert instruction_of("Read {path}") == "Read the document"


def test_tonight_creates_the_engines_nightly_job_and_drives_it(engine, tmp_path):  # noqa: F811
    folder = _folder(tmp_path)
    job = asyncio.run(tonight(folder, "*.txt", "Extract the total of {name}", transport=engine))
    assert isinstance(job, NightlyJob) and job.status == "waiting" and job.id
    sent = [body for method, path, body in engine.requests if method == "POST" and path == "/api/batch-jobs"]
    assert sent[-1]["instruction"] == "Extract the total of the document"
    files = asyncio.run(job.files())
    assert sorted(f["path"].rsplit("/", 1)[-1] for f in files) == ["a.txt", "b.txt"]
    assert asyncio.run(job.refresh()).status == "waiting" and not job.ended
    assert asyncio.run(job.cancel()).status == "cancelled" and job.ended
    assert asyncio.run(job.wait(poll_s=0, timeout_s=1)).status == "cancelled"
    asyncio.run(job.delete())
    assert all(j["id"] != job.id for j in engine.request("GET", "/api/batch-jobs")["jobs"])


def test_for_each_file_tonight_is_the_same_job(engine, tmp_path):  # noqa: F811
    folder = _folder(tmp_path)
    job = asyncio.run(for_each_file(folder, "*.md", "", transport=engine, when="tonight", preset="summarize",
                                    title="Notes"))
    assert isinstance(job, NightlyJob) and job.title == "Notes" and job.record["preset"] == "summarize"
    with pytest.raises(ValueError, match="when"):
        asyncio.run(for_each_file(folder, "*.md", "x", transport=engine, when="later"))
