"""
The identity of weights across engines (engine/llm/engines/identity.py): the same file (path, link, Ollama blob and a
copy of it) is the same model; another quantisation (another size) or other bytes of the same size never are; a
colibrì import names its GGUF in gguf.json and stops matching when that file changed. A twin the owner declared
(same_as) stands for its model only with the same architecture, quantisation and size, a draft, no adapter and the
model's tools and thinking.
"""

from __future__ import annotations

import asyncio
import json
import os

from engine.llm.engines import identity

BLOB = "sha256-" + "ab" * 32


def gguf(path, payload: bytes, size: int | None = None):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = payload + b"\0" * max(0, (size or len(payload)) - len(payload))
    path.write_bytes(body)
    return path


def test_the_same_file_a_link_and_a_copy_are_the_same_weights(tmp_path):
    original = gguf(tmp_path / "models" / "Qwen-Q4_K_M.gguf", b"GGUF-q4km", 3 * identity.EDGE_BYTES)
    link = tmp_path / "link.gguf"
    os.symlink(original, link)
    copy = gguf(tmp_path / "blobs" / BLOB, original.read_bytes())
    first, linked, copied = (identity.weights_of_file(p) for p in (original, link, copy))
    assert linked.path == first.path and identity.same_weights(first, linked)
    assert copied.digest == "sha256:" + "ab" * 32 and first.digest == ""
    assert identity.same_weights(first, copied)                   # size + fingerprint (only one side has a digest)


def test_another_quantisation_is_never_the_same_model(tmp_path):
    q4 = identity.weights_of_file(gguf(tmp_path / "Qwen-Q4_K_M.gguf", b"GGUF-q4km", 4096))
    q8 = identity.weights_of_file(gguf(tmp_path / "Qwen-Q8_0.gguf", b"GGUF-q8", 8192))
    assert not identity.same_weights(q4, q8)                        # another size: never compared further
    same_size = identity.weights_of_file(gguf(tmp_path / "Other.gguf", b"GGUF-xxxx", 4096))
    assert not identity.same_weights(q4, same_size)                 # same size, other bytes: the fingerprint differs
    one = identity.Weights(path="/a", size=10, digest="sha256:" + "1" * 64)
    two = identity.Weights(path="/b", size=10, digest="sha256:" + "2" * 64)
    assert not identity.same_weights(one, two)                      # two blobs with different digests
    assert not identity.same_weights(q4, None) and not identity.same_weights(None, None)


def test_missing_files_have_no_weights(tmp_path):
    assert identity.weights_of_file(tmp_path / "nothing.gguf") is None
    assert identity.weights_of_file("") is None and identity.weights_of_file(tmp_path) is None


def test_the_fingerprint_is_cached_and_follows_a_change(tmp_path):
    path = gguf(tmp_path / "m.gguf", b"one", 100)
    weights = identity.weights_of_file(path)
    first = identity.fingerprint(weights)
    assert first and identity.fingerprint(weights) == first
    path.write_bytes(b"two" + b"\0" * 97)
    os.utime(path, ns=(1, 1))
    assert identity.fingerprint(identity.weights_of_file(path)) != first


def colibri_folder(root, name, source, *, size=None, fmt=identity.COLIBRI_FORMAT, parts=1):
    folder = root / f"{name}.colibri"
    folder.mkdir(parents=True)
    meta = {"format": fmt, "gguf": str(source), "mode": "link", "parts": parts,
            "size": size if size is not None else source.stat().st_size}
    (folder / "gguf.json").write_text(json.dumps(meta))
    return folder


def test_a_colibri_import_names_its_gguf(tmp_path):
    source = gguf(tmp_path / "models" / "Inkling-Q4_K_M.gguf", b"GGUF-inkling", 5000)
    folder = colibri_folder(tmp_path / "colibri", "Inkling-Q4_K_M", source)
    found = identity.colibri_import(folder)
    assert found.model_id == "Inkling-Q4_K_M" and identity.same_weights(found.weights, identity.weights_of_file(source))
    assert identity.colibri_import(folder, "inkling").model_id == "inkling"


def test_a_changed_or_unknown_import_has_no_weights(tmp_path):
    source = gguf(tmp_path / "m.gguf", b"GGUF", 100)
    assert identity.colibri_import(colibri_folder(tmp_path, "stale", source, size=99)).weights is None
    assert identity.colibri_import(colibri_folder(tmp_path, "other", source, fmt="v9")).weights is None
    assert identity.colibri_import(colibri_folder(tmp_path, "split", source, parts=2)).weights is None
    bare = tmp_path / "bare.colibri"
    bare.mkdir()
    assert identity.colibri_import(bare).weights is None
    assert identity.colibri_import(tmp_path / "missing.colibri") is None


def test_model_path_is_one_import_or_a_folder_of_them(tmp_path):
    first = gguf(tmp_path / "a.gguf", b"A", 10)
    second = gguf(tmp_path / "b.gguf", b"B", 20)
    root = tmp_path / "colibri-models"
    colibri_folder(root, "A-Q4", first)
    colibri_folder(root, "B-Q8", second)
    (root / "notes.txt").write_text("x")
    assert [item.model_id for item in identity.colibri_imports(str(root))] == ["A-Q4", "B-Q8"]
    assert [item.model_id for item in identity.colibri_imports(str(root / "A-Q4.colibri"), "alpha")] == ["alpha"]
    assert identity.colibri_imports("") == [] and identity.colibri_imports(str(tmp_path / "none")) == []


def test_a_hugging_face_folder_and_its_served_name(tmp_path):
    folder = tmp_path / "Qwen3-4B-AWQ"
    folder.mkdir()
    assert not identity.hf_folder(str(folder))
    (folder / "config.json").write_text("{}")
    (folder / "model.safetensors").write_bytes(b"x")
    assert identity.hf_folder(str(folder)) and not identity.hf_folder("")
    assert identity.served_id(str(folder)) == "Qwen3-4B-AWQ" and identity.served_id(str(folder), "qwen") == "qwen"
    assert identity.served_id(str(tmp_path / "X.colibri")) == "X"


def test_an_ollama_model_is_its_blob(tmp_path):
    blob = gguf(tmp_path / "blobs" / BLOB, b"GGUF", 64)

    class Ollama:
        async def show_model(self, model):
            if model == "gone":
                raise RuntimeError("not found")
            return {"modelfile": f"FROM {blob}\nTEMPLATE x"}

    found = asyncio.run(identity.ollama_weights(Ollama(), "qwen3.5:4b"))
    assert found.path == str(blob) and found.digest.startswith("sha256:")
    assert asyncio.run(identity.ollama_weights(Ollama(), "gone")) is None


# ------------------------------------------------------------------ a twin the owner declared (same_as)
def twin_case(tmp_path, *, quant="Q4_K_M", architecture="qwen35", size=104_000, draft="draft-mtp", adapter="",
              capabilities=("completion", "tools", "thinking")):
    from engine.llm.backends.llamacpp.local_models import LocalModel
    from engine.llm.catalogue.model_registry import ModelInfo

    blob = identity.weights_of_file(gguf(tmp_path / "blobs" / BLOB, b"GGUF-ollama", 100_000))
    twin = identity.weights_of_file(gguf(tmp_path / "models" / "Quill-Q4_K_M.gguf", b"GGUF-unsloth", size))
    model = ModelInfo(name="quill:9b", capabilities=["completion", "vision", "tools", "thinking"],
                      architecture="qwen35", quantization="Q4_K_M")
    info = ModelInfo(name="quill-mtp", source="llamacpp", capabilities=list(capabilities), architecture=architecture,
                     quantization=quant)
    local = LocalModel(name="quill-mtp", gguf=twin.path, draft_type=draft, default_adapter=adapter,
                       adapters={"a": "a.gguf"} if adapter else {}, same_as="quill:9b")
    return model, info, local, blob, twin


def test_a_twin_of_the_same_quantisation_with_a_draft_stands_for_the_model(tmp_path):
    model, info, local, blob, twin = twin_case(tmp_path)
    assert identity.twin_problem(model, info, local, blob, twin) == ""          # vision may be missing: per turn
    model.quantization = "q4_K_M"                                               # Ollama's spelling: the same type
    assert identity.twin_problem(model, info, local, blob, twin) == ""
    assert identity.twin_problem(model, info, local, blob, blob) == ""          # the very file: nothing to compare


def test_a_twin_that_would_change_the_answers_is_refused(tmp_path):
    cases = {
        "another quantisation (Q8_0, the model is Q4_K_M): another model": {"quant": "Q8_0"},
        "the quantisation of one of the two is not known": {"quant": None},
        "another architecture (llama, the model is qwen35)": {"architecture": "llama"},
        "it has no speculative draft: llama.cpp reads the Ollama model's own file instead": {"draft": ""},
        "it applies the adapter a, which changes the answers": {"adapter": "a"},
        "it lacks tools": {"capabilities": ("completion", "thinking")},
    }
    for index, (problem, change) in enumerate(cases.items()):
        model, info, local, blob, twin = twin_case(tmp_path / str(index), **change)
        assert identity.twin_problem(model, info, local, blob, twin) == problem
    model, info, local, blob, twin = twin_case(tmp_path / "big", size=200_000)       # same_as naming another size
    assert identity.twin_problem(model, info, local, blob, twin).endswith("GB: a model of another size")
    model, info, local, blob, twin = twin_case(tmp_path / "x")
    assert identity.twin_problem(model, None, local, blob, twin).startswith("not in the model list")
    assert identity.twin_problem(model, info, local, blob, None) == "its GGUF or the model's is not readable"
