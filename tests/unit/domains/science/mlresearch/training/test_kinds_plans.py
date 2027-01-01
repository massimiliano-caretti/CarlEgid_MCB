"""
UNS-28: the data and the plans of the other kinds of run (engine/domains/science/mlresearch/training/kinds), pure and
on temporary folders: the pairs / triplets an embedding run reads (explicit columns, lists, imported chats), its
held-out split and retrieval measure; the recordings a voice run reads (WAV headers only); the embedding planner's
method / batch / gradient cache choice and refusals; the voice planner's consent, checkpoint, package and memory
checks; vision is the LoRA path (FEAT-10).
"""

from __future__ import annotations

import json
import wave

import pytest

from engine.domains.science.mlresearch.training import kinds
from engine.domains.science.mlresearch.training.kinds import embedding_plan, pairs, voice_data, voice_plan

GPU = {"accelerator": "cuda", "gpus": [{"free_mb": 7000, "compute_capability": 8.6}], "ram_mb": 64000}
FULL_ENV = {"torch": "2.6", "transformers": "4.57", "sentence-transformers": "5.1", "peft": "0.17"}


def _jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def _wav(path, seconds: float, rate: int = 22050):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(rate)
        audio.writeframes(b"\0\0" * int(seconds * rate))


# --------------------------------------------------------------------------- #
# Kinds
# --------------------------------------------------------------------------- #

def test_absent_kind_is_lora_and_vision_is_the_lora_path():
    assert kinds.kind_of({}) == "lora" and kinds.kind_of({"kind": "Embedding"}) == "embedding"
    assert kinds.kind_of({"kind": "vision"}) == "lora"                 # FEAT-10: lora_vision.py on the LoRA path
    with pytest.raises(ValueError, match="kind: one of"):
        kinds.kind_of({"kind": "dpo"})
    assert kinds.of_job({}) == "lora" and kinds.of_job({"kind": "voice"}) == "voice"


# --------------------------------------------------------------------------- #
# Pairs and the retrieval measure
# --------------------------------------------------------------------------- #

def test_rows_from_pairs_triplets_lists_and_imported_chats():
    assert pairs.rows_of({"query": "q", "pos": ["a", "b"], "neg": ["n"]}) == (
        [{"anchor": "q", "positive": "a", "negative": "n"}, {"anchor": "q", "positive": "b"}], "")
    assert pairs.rows_of({"anchor": "q", "positive": "p"})[0] == [{"anchor": "q", "positive": "p"}]
    chat = {"messages": [{"role": "system", "content": "s"}, {"role": "user", "content": "how?"},
                         {"role": "assistant", "content": "like this"}]}
    assert pairs.rows_of(chat) == ([{"anchor": "how?", "positive": "like this"}], "")
    assert pairs.rows_of({"query": "q"}) == ([], "a query without a positive")
    assert pairs.rows_of({"text": "plain"})[1].startswith("no query")


def test_the_held_out_split_is_by_query_and_the_same_on_every_run(tmp_path):
    rows = [{"query": f"q{index}", "positive": f"p{index}"} for index in range(400)]
    rows += [{"query": "q1", "positive": "another"}, {"bad": 1}]
    _jsonl(tmp_path / "train.jsonl", rows)
    (tmp_path / "train.jsonl").write_text((tmp_path / "train.jsonl").read_text() + "not json\n")
    train, held, source, dropped = pairs.split(tmp_path, seed=7)
    again = pairs.split(tmp_path, seed=7)
    assert (train, held) == again[:2] and "10% of train.jsonl" in source and 15 < len(held) < 70
    assert not {row["anchor"] for row in train} & {row["anchor"] for row in held}
    assert dropped == {"not valid JSON": 1, "no query / positive columns and no user / assistant turns": 1}
    _jsonl(tmp_path / "validation.jsonl", [{"query": "v", "positive": "w"}])
    assert pairs.split(tmp_path)[2] == "validation.jsonl" and len(pairs.split(tmp_path)[0]) == 401
    facts = pairs.facts(tmp_path)
    assert facts["train"] == 401 and facts["held_out"] == 1 and facts["triplets"] == 0


def test_the_measure_from_ranked_documents():
    queries, corpus, relevant = pairs.eval_set([{"anchor": "a", "positive": "x", "negative": "n"},
                                                 {"anchor": "a", "positive": "y"}, {"anchor": "b", "positive": "z"}])
    assert queries == ["a", "b"] and corpus == ["x", "n", "y", "z"] and relevant == [{0, 2}, {3}]
    perfect = pairs.scores([[0, 2, 1, 3], [3, 0, 1, 2]], relevant)
    assert perfect == {"queries": 2, "recall@1": 0.75, "recall@5": 1.0, "recall@10": 1.0, "mrr@10": 1.0,
                       "ndcg@10": 1.0}
    worse = pairs.scores([[1, 3, 0, 2], [0, 1, 2, 3]], relevant)
    assert worse["mrr@10"] == round((1 / 3 + 1 / 4) / 2, 4) and worse["recall@1"] == 0.0
    change = pairs.compared(worse, perfect)
    assert change["better"] and change["delta"]["ndcg@10"] > 0 and change["too_few_queries"]
    assert pairs.scores([], []) == {"queries": 0}


# --------------------------------------------------------------------------- #
# Recordings
# --------------------------------------------------------------------------- #

def test_recordings_from_metadata_and_jsonl_with_every_drop_named(tmp_path):
    folder = tmp_path / "voice"
    _wav(folder / "wavs" / "a.wav", 2.0)
    _wav(folder / "wavs" / "b.wav", 30.0)
    _wav(tmp_path / "outside.wav", 2.0)
    (folder / "wavs" / "c.wav").write_bytes(b"not a wav")
    (folder / "metadata.csv").write_text("a|ciao a tutti\nb|troppo lungo\nc|rotto\nd|manca\ne|\n"
                                         f"{tmp_path / 'outside.wav'}|fuori\n", encoding="utf-8")
    facts = voice_data.facts(folder)
    assert facts["clips"] == 1 and facts["total_s"] == 2.0 and facts["rates"] == {"22050": 1}
    assert facts["dropped"] == {"shorter than 0.5 s or longer than 20 s": 1,
                                "not a WAV file (convert it to WAV first)": 1, "audio file missing": 1,
                                "no transcript": 1, "outside the dataset folder (the run reads only that folder)": 1}
    other = tmp_path / "jsonl"
    _wav(other / "clips" / "x.wav", 3.0, 24000)
    _jsonl(other / "train.jsonl", [{"audio": "clips/x.wav", "text": "hello"}, {"path": "clips/none.wav", "text": "?"}])
    usable, dropped, _ = voice_data.checked(other)
    assert [clip["seconds"] for clip in usable] == [3.0] and dropped == {"audio file missing": 1}
    written = voice_data.write_metadata(usable, tmp_path / "run" / "metadata.csv")
    assert written.read_text().strip() == f"{other / 'clips' / 'x.wav'}|hello"


# --------------------------------------------------------------------------- #
# The embedding planner
# --------------------------------------------------------------------------- #

def _encoder(tmp_path, params: int = 22_000_000, marked: bool = True, model_type: str = "bert"):
    folder = tmp_path / f"encoder-{model_type}-{marked}"
    folder.mkdir()
    (folder / "config.json").write_text(json.dumps({"model_type": model_type, "hidden_size": 384,
                                                    "num_hidden_layers": 6, "max_position_embeddings": 512,
                                                    "torch_dtype": "float32"}))
    if marked:
        (folder / "modules.json").write_text("[]")
        (folder / "sentence_bert_config.json").write_text(json.dumps({"max_seq_length": 256}))
    with (folder / "model.safetensors").open("wb") as handle:
        handle.truncate(params * 4)
    return folder


def test_read_encoder_accepts_embedding_folders_and_names_what_is_wrong(tmp_path):
    model = embedding_plan.read_encoder(_encoder(tmp_path))
    assert model["params_m"] == 22.0 and model["max_tokens"] == 256 and model["sentence_transformers"]
    with pytest.raises(ValueError, match="not a sentence-embedding model"):
        embedding_plan.read_encoder(_encoder(tmp_path, marked=False, model_type="qwen2"))
    with pytest.raises(ValueError, match="never downloaded"):
        embedding_plan.read_encoder(tmp_path / "missing")


def test_carlegids_own_model_is_named_with_its_source_never_downloaded():
    from types import SimpleNamespace

    row = embedding_plan.carlegid_model(SimpleNamespace(memory=SimpleNamespace(embedding_model="bge-m3")))
    assert row["repo"] == "BAAI/bge-m3" and "only with your OK" in row["download"]


DATA = {"train": 5000, "held_out": 300, "triplets": 0, "p95_chars": 600, "held_out_source": "validation.jsonl"}
BIG = {"params_m": 568, "hidden": 1024, "layers": 24, "max_tokens": 8192, "sentence_transformers": True}
SMALL = {"params_m": 22, "hidden": 384, "layers": 6, "max_tokens": 256, "sentence_transformers": True}


def test_a_small_model_trains_whole_with_the_full_batch():
    plan = embedding_plan.plan(SMALL, DATA, GPU, "/env/python", FULL_ENV)
    assert plan["ok"] and plan["method"] == "full" and plan["loss"] == "in_batch"
    assert plan["batch_size"] == plan["mini_batch"] == 64 and plan["seq_len"] == 172 and plan["device"] == "cuda"
    assert plan["total_steps"] == 79 and plan["learning_rate"] == 2e-5 and plan["estimated_mb"] < 7000 * 0.9


def test_a_large_model_keeps_its_batch_in_mini_batches_with_lora():
    plan = embedding_plan.plan(BIG, DATA, GPU, "/env/python", FULL_ENV)
    assert plan["ok"] and plan["method"] == "lora" and plan["loss"] == "cached_in_batch"
    assert plan["batch_size"] == 64 and plan["mini_batch"] < 64 and plan["estimated_mb"] <= plan["budget_mb"]
    assert any("gradient cache" in note for note in plan["notes"])
    missing = embedding_plan.plan(BIG, DATA, GPU, "/env/python", {**FULL_ENV, "peft": None})
    assert not missing["ok"] and missing["install"] == ["/env/python -m pip install peft"]


def test_the_embedding_plan_refuses_with_the_reason_and_never_installs():
    no_lib = embedding_plan.plan(SMALL, DATA, GPU, "/env/python", {"torch": "2"})
    assert not no_lib["ok"] and "missing in /env/python: transformers, sentence-transformers" in no_lib["reason"]
    assert no_lib["install"] == ["/env/python -m pip install transformers sentence-transformers"]
    assert "no held-out" in embedding_plan.plan(SMALL, {**DATA, "held_out": 0}, GPU, "/p", FULL_ENV)["reason"]
    assert "no training pairs" in embedding_plan.plan(SMALL, {**DATA, "train": 0}, GPU, "/p", FULL_ENV)["reason"]
    tiny_gpu = {"accelerator": "cuda", "gpus": [{"free_mb": 600}]}
    assert "not enough memory" in embedding_plan.plan(BIG, DATA, tiny_gpu, "/p", FULL_ENV)["reason"]
    nowhere = embedding_plan.plan(SMALL, DATA, GPU, None, {})
    assert not nowhere["ok"] and nowhere["install"][0].startswith("conda create")


# --------------------------------------------------------------------------- #
# The voice planner
# --------------------------------------------------------------------------- #

VOICE_ENV = {name: "1" for name in voice_plan.REQUIRED}
CLIPS = {"clips": 400, "total_s": 2400.0, "rates": {"22050": 400}}


def test_consent_is_required_for_every_voice():
    assert voice_plan.consent_refusal("own") == voice_plan.consent_refusal("given") == ""
    for value in (None, "", "yes", True):
        assert "declaration of consent" in voice_plan.consent_refusal(value)
    plan = voice_plan.plan(CLIPS, GPU, "/v/python", VOICE_ENV, True, consent=None, base=None, base_reason="x")
    assert not plan["ok"] and "declaration of consent" in plan["reason"]


def test_the_base_must_be_a_training_checkpoint(tmp_path):
    voice = tmp_path / "it_IT-paola-medium.onnx"
    voice.write_bytes(b"x")
    base, why = voice_plan.base_checkpoint(voice)
    assert base is None and "not a training checkpoint" in why and "rhasspy/piper-checkpoints" in why
    folder = tmp_path / "ckpts"
    folder.mkdir()
    (folder / "epoch=1.ckpt").write_bytes(b"x")
    assert voice_plan.base_checkpoint(folder) == (folder / "epoch=1.ckpt", "")
    (folder / "epoch=2.ckpt").write_bytes(b"x")
    assert "2 .ckpt files" in voice_plan.base_checkpoint(folder)[1]
    assert "choose the Piper" in voice_plan.base_checkpoint("")[1]


def test_the_voice_plan_checks_packages_extension_recordings_and_memory(tmp_path):
    base = tmp_path / "base.ckpt"
    base.write_bytes(b"x")
    ready = voice_plan.plan(CLIPS, GPU, "/v/python", VOICE_ENV, True, consent="own", base=base, base_reason="",
                            language="it")
    assert ready["ok"] and ready["batch_size"] == 16 and ready["estimated_mb"] == 1500 + 16 * 300
    assert ready["total_steps"] >= voice_plan.TARGET_STEPS and ready["consent"] == "own"
    missing = voice_plan.plan(CLIPS, GPU, "/v/python", {"piper-tts": "1.8"}, True, consent="own", base=base,
                              base_reason="", language="it")
    assert not missing["ok"] and missing["install"] == ['/v/python -m pip install "piper-tts[train]"']
    unbuilt = voice_plan.plan(CLIPS, GPU, "/v/python", VOICE_ENV, False, consent="given", base=base, base_reason="",
                              language="it")
    assert not unbuilt["ok"] and "build_ext --inplace" in unbuilt["install"][0]
    few = voice_plan.plan({"clips": 5, "total_s": 20}, GPU, "/v", VOICE_ENV, True, consent="own", base=base,
                          base_reason="", language="it")
    assert "at least 20 clips" in few["reason"]
    assert "language" in voice_plan.plan(CLIPS, GPU, "/v", VOICE_ENV, True, consent="own", base=base,
                                         base_reason="")["reason"]
    small_gpu = {"accelerator": "cuda", "gpus": [{"free_mb": 1500}]}
    assert "not enough memory" in voice_plan.plan(CLIPS, small_gpu, "/v", VOICE_ENV, True, consent="own", base=base,
                                                  base_reason="", language="it")["reason"]


def test_the_alignment_extension_is_found_on_the_filesystem(tmp_path):
    folder = tmp_path / "piper" / "train" / "vits" / "monotonic_align" / "monotonic_align"
    assert not voice_plan.monotonic_built(tmp_path) and not voice_plan.monotonic_built(None)
    folder.mkdir(parents=True)
    (folder / "core.cpython-312-x86_64-linux-gnu.so").write_bytes(b"")
    assert voice_plan.monotonic_built(tmp_path)
