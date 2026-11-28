"""
UNS-9: the Model Hub's engine side against a fake Hub (tests/support/fake_hub.py, an httpx.MockTransport: no
network). Search sends the words and returns the next cursor; a repository's GGUF files become quantisation choices;
the shape comes from the base model's config.json or a GGUF header read from its first bytes; the estimate uses the
model guide's fit for this computer and the usual GPUs; a download is resumable, checked against the Hub's sha256 or
git blob id, never replaces a file, records its source and is scanned; nothing is fetched without a valid consent.
"""

from __future__ import annotations

import asyncio
import hashlib
import json

import pytest

from engine.domains.science.mlresearch.model_hub import downloads, fetch, fit, gguf_head, hf_api, quants, repo_view
from engine.llm.catalogue.model_catalogue import Machine
from tests.support.fake_hub import BASE, REPO, SHA, FakeHub, gguf_header

ROOM = fit.Room(Machine(8192, True, [], 32000, 8), 921, 3200)


@pytest.fixture
def hub(monkeypatch):
    fake = FakeHub()
    monkeypatch.setattr(hf_api, "TRANSPORT", fake.transport())
    repo_view.reset()
    yield fake
    repo_view.reset()


def run(coroutine):
    return asyncio.run(coroutine)


def test_search_sends_the_words_and_reads_the_next_cursor(hub):
    answer = run(hf_api.search("tiny", "model", "downloads", gguf_only=True))
    assert [row["id"] for row in answer["results"]] == [REPO, BASE] and answer["next"] == "NEXT1"
    first = answer["results"][0]
    assert first["gguf"] and first["licence"] == "apache-2.0" and first["downloads"] == 12400
    params = hub.requests[-1].url.params
    assert params["search"] == "tiny" and params["sort"] == "downloads" and params["filter"] == "gguf"
    assert "authorization" not in {key.lower() for key in hub.requests[-1].headers}            # no token, ever
    assert run(hf_api.search("tiny", cursor="NEXT1"))["next"] == ""


def test_names_are_checked_before_any_request(hub):
    for bad in ("../etc", "a/b/c", "", "a b"):
        with pytest.raises(hf_api.HubError):
            hf_api.repo_id(bad)
    for bad in ("../x", "/etc/passwd", "a//b", "a/../b"):
        with pytest.raises(hf_api.HubError):
            hf_api.file_name(bad)
    assert hf_api.repo_id("https://huggingface.co/acme/tiny") == "acme/tiny"
    assert hub.requests == []


def test_quantisation_choices_from_file_names():
    files = [{"name": n, "size": s} for n, s in (("m-Q4_K_M.gguf", 4), ("m-UD-Q5_K_XL.gguf", 5), ("mmproj-m-F16.gguf", 1),
                                                 ("BF16/m-BF16-00001-of-00002.gguf", 8), ("BF16/m-BF16-00002-of-00002.gguf", 8),
                                                 ("m-IQ4_XS.gguf", 3), ("config.json", 1))]
    offered = quants.choices(files)
    assert [row["label"] for row in offered["choices"]] == ["BF16", "UD-Q5_K_XL", "Q4_K_M", "IQ4_XS"]
    split = offered["choices"][0]
    assert split["parts"] == 2 and split["complete"] and split["size"] == 16 and len(split["files"]) == 2
    assert [row["name"] for row in offered["projectors"]] == ["mmproj-m-F16.gguf"]
    measured = quants.choices([{"name": "m-Q4_K_M.gguf", "size": 5_000_000_000}], params=8_000_000_000)["choices"][0]
    assert measured["bits"] == 5.0 and measured["bits_measured"]
    assert quants.weights([{"name": "model.safetensors", "size": 3}, {"name": "pytorch_model.bin", "size": 9}]) == \
        {"format": "safetensors", "files": ["model.safetensors"], "size": 3}


def test_a_gguf_header_from_its_first_bytes():
    data = gguf_header()
    head = gguf_head.read_head(data[:4096])                          # cut inside the vocabulary
    assert head["complete"] is False and head["architecture"] == "tiny" and head["quantization"] == "MOSTLY_Q4_K_M"
    assert fit.shape_of(head["model_info"]) == {"layers": 4, "heads": 4, "kv_heads": 2, "context": 8192, "head_dim": 0}
    assert gguf_head.read_head(data)["complete"] is True
    with pytest.raises(ValueError):
        gguf_head.read_head(b"NOPE" + data[4:])


def test_the_estimate_reuses_the_model_guides_fit_here_and_on_other_gpus():
    config = {"num_hidden_layers": 36, "hidden_size": 4096, "num_attention_heads": 32, "num_key_value_heads": 8,
              "head_dim": 128, "max_position_embeddings": 40960}
    info = fit.info_from_config(config)
    result = fit.estimate("Q4_K_M", 5_000_000_000, 8_200_000_000, info, 40960, ROOM)
    assert result["here"]["verdict"] == "gpu" and 8192 <= result["here"]["num_ctx"] <= 40960
    by_gb = {row["gb"]: row for row in result["gpus"]}
    assert by_gb[4]["verdict"] == "split" and by_gb[80]["num_ctx"] >= by_gb[8]["num_ctx"]
    assert [row["context"] for row in result["contexts"]] == [4096, 8192, 32768]
    assert result["contexts"][0]["total_mb"] < result["contexts"][-1]["total_mb"]
    big = fit.estimate("BF16", 70_000_000_000, 35_000_000_000, info, 40960, ROOM)
    assert big["here"]["verdict"] == "too_big"
    tuning = fit.fine_tuning({**config, "vocab_size": 151936, "intermediate_size": 12288, "hidden_act": "silu"},
                             16_400_000_000, ROOM)
    assert tuning["qlora"]["total_mb"] < tuning["lora"]["total_mb"] and tuning["lora"]["fits_here"] is False


def test_a_repository_view_and_its_header_read(hub):
    view = run(repo_view.view(REPO, "model", ROOM))
    assert view["info"]["sha"] == SHA and view["shape_from"] == f"config.json of {BASE}"
    assert [row["label"] for row in view["choices"]] == ["Q8_0", "Q4_K_M"] and view["projectors"]
    assert view["choices"][0]["estimate"]["here"]["verdict"] == "gpu" and view["pickle_files"] == ["pytorch_model.bin"]
    asked = len(hub.requests)
    assert run(repo_view.view(REPO, "model", ROOM))["info"]["sha"] == SHA and len(hub.requests) == asked      # kept
    hub.configs[BASE] = {}
    repo_view.reset()
    bare = run(repo_view.view(REPO, "model", ROOM))
    assert bare["header_needed"] and not bare["shape"]
    header = run(repo_view.read_header(REPO, "tiny-chat-Q4_K_M.gguf", ROOM))
    assert header["shape_from"] == "gguf header" and header["shape"]["layers"] == 4 and header["header"]["bytes_read"] > 0
    assert hub.requests[-1].headers["range"].startswith("bytes=0-")


def _consent(tmp_path, hub, name="tiny-chat-Q4_K_M.gguf"):
    queue = downloads.Downloads(tmp_path / "records.jsonl")
    info = run(repo_view.load(REPO))["info"]
    return queue, queue.prepare(info, name, tmp_path / "models")


def test_nothing_is_fetched_without_a_valid_consent(tmp_path, hub):
    queue, consent = _consent(tmp_path, hub)
    assert consent["destination"] == str(tmp_path / "models" / "tiny-chat-GGUF" / "tiny-chat-Q4_K_M.gguf")
    assert consent["licence_check"]["class"] == "permissive" and consent["checksum"] == "sha256" and not consent["pickle"]

    async def attempts():
        for token in ("", "forged", consent["token"] + "x"):
            with pytest.raises(PermissionError):
                queue.start(token, None)
        bin_consent = queue.prepare(repo_view.entry_info(REPO, "model"), "pytorch_model.bin", tmp_path / "models")
        with pytest.raises(PermissionError, match="pickle"):
            queue.start(bin_consent["token"], None)
    run(attempts())
    assert hub.downloads() == [] and queue.snapshot()["jobs"] == []


def _download(queue, token, allow_pickle=False):
    async def go():
        job = queue.start(token, None, allow_pickle)
        while job.state in ("queued", "running", "checking"):
            await asyncio.sleep(0.01)
        return job
    return run(go())


def test_a_download_is_checked_placed_recorded_and_scanned(tmp_path, hub):
    queue, consent = _consent(tmp_path, hub)
    job = _download(queue, consent["token"])
    assert job.state == "done" and job.checksum == "sha256", job.error
    target = tmp_path / "models" / "tiny-chat-GGUF" / "tiny-chat-Q4_K_M.gguf"
    assert target.read_bytes() == hub.files["tiny-chat-Q4_K_M.gguf"] and job.scan["verdict"] == "safe"
    source = json.loads((target.parent / ".carlegid_source.json").read_text())
    assert source["repo"] == REPO and source["revision"] == SHA
    assert hub.downloads()[-1].endswith(f"/{REPO}/resolve/{SHA}/tiny-chat-Q4_K_M.gguf")
    with pytest.raises(PermissionError):                              # the token was single use
        queue.start(consent["token"], None)
    again = queue.prepare(repo_view.entry_info(REPO, "model"), "tiny-chat-Q4_K_M.gguf", tmp_path / "models")
    assert again["exists"]
    second = _download(queue, again["token"])
    assert second.destination.endswith("tiny-chat-Q4_K_M_2.gguf") and target.read_bytes()   # never replaced
    record = [json.loads(line) for line in (tmp_path / "records.jsonl").read_text().splitlines()]
    assert [row["state"] for row in record] == ["done", "done"] and "user_id" not in record[0]


def test_a_cut_transfer_resumes_with_a_range_and_a_wrong_checksum_is_kept_apart(tmp_path, hub):
    queue, consent = _consent(tmp_path, hub)
    hub.fail_after = 1000
    first = _download(queue, consent["token"])
    assert first.state == "failed"
    part = tmp_path / "models" / "tiny-chat-GGUF" / "tiny-chat-Q4_K_M.gguf.part"
    assert part.stat().st_size == 1000
    resumed = _download(queue, queue.prepare(repo_view.entry_info(REPO, "model"), "tiny-chat-Q4_K_M.gguf",
                                             tmp_path / "models")["token"])
    assert resumed.state == "done" and resumed.resumed_from == 1000 and hub.requests[-1].headers["range"] == "bytes=1000-"
    hub.files["tiny-chat-Q8_0.gguf"] = b"tampered" + hub.files["tiny-chat-Q8_0.gguf"][8:]
    info = dict(repo_view.entry_info(REPO, "model"))                 # the checksum the page read before the change
    bad = _download(queue, queue.prepare(info, "tiny-chat-Q8_0.gguf", tmp_path / "models")["token"])
    assert bad.state == "failed" and "does not match" in bad.error
    folder = tmp_path / "models" / "tiny-chat-GGUF"
    assert (folder / "tiny-chat-Q8_0.gguf.mismatch").exists() and not (folder / "tiny-chat-Q8_0.gguf").exists()


def test_a_small_file_is_checked_by_its_git_blob_id(tmp_path, hub):
    queue, consent = _consent(tmp_path, hub, "README.md")
    assert consent["checksum"] == "git blob sha1"
    job = _download(queue, consent["token"])
    assert job.state == "done" and job.checksum == "git blob sha1"


def test_a_server_ignoring_the_range_starts_again(tmp_path, hub):
    part = tmp_path / "f.gguf.part"
    data = hub.files["tiny-chat-Q4_K_M.gguf"]
    url = hf_api.file_url(REPO, "tiny-chat-Q4_K_M.gguf", SHA)
    identity = {"url": url, "revision": SHA, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "blob": ""}
    part.write_bytes(data[:500])
    fetch.sidecar(part).write_text(json.dumps(identity, sort_keys=True))
    hub.ignore_range = True
    result = run(fetch.fetch(url, part, size=len(data), sha256=identity["sha256"], revision=SHA))
    assert result["resumed_from"] == 0 and part.read_bytes() == data


def test_stop_keeps_the_part(tmp_path, hub):
    data = hub.files["tiny-chat-Q8_0.gguf"]
    stop = asyncio.Event()
    stop.set()
    with pytest.raises(fetch.FetchStopped):
        run(fetch.fetch(hf_api.file_url(REPO, "tiny-chat-Q8_0.gguf", SHA), tmp_path / "f.part", size=len(data),
                        sha256=hashlib.sha256(data).hexdigest(), revision=SHA, stop=stop))
    assert (tmp_path / "f.part").exists() and fetch.sidecar(tmp_path / "f.part").exists()


def test_another_repository_of_the_same_name_gets_its_own_folder(tmp_path):
    from engine.security.model_scan.remote_code import write_source

    root = tmp_path / "models"
    assert downloads.folder_for(root, "acme/tiny") == root / "tiny"
    (root / "tiny").mkdir(parents=True)
    write_source(root / "tiny", "acme/tiny", SHA, {})
    assert downloads.folder_for(root, "acme/tiny") == root / "tiny"
    assert downloads.folder_for(root, "other/tiny") == root / "other__tiny"
    (root / "handmade").mkdir()                                     # a folder without a record: the same model's
    assert downloads.folder_for(root, "acme/handmade") == root / "handmade"
