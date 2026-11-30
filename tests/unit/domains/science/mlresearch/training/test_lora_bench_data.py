"""
The fixed dataset of the backend measurement (scripts/training/lora_bench_data.py, I213 A6): built offline from the
repository's docs, the same examples in the same order every time, and fixed batches cycled when there are fewer
items; plus the per-module seed that makes the LoRA start identical across loaders (lora_bench_child.module_seed).
"""

from __future__ import annotations

import importlib

from tests.support.script_folders import add_script_folders

add_script_folders("training")
data = importlib.import_module("lora_bench_data")
child = importlib.import_module("lora_bench_child")


def test_examples_are_stable_chat_pairs_from_the_docs(tmp_path):
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "b.md").write_text("# T\n\n## One\n\n" + "a" * 500 + "\n\n## Short\n\ntoo short\n\n### Two\n\n" + "b" * 3000)
    (docs / "a.md").write_text("## Zero\n\n" + "z" * 450)
    first = data.examples(10, tmp_path)
    assert first == data.examples(10, tmp_path)
    assert [e["messages"][0]["content"] for e in first] == [
        'What does the section "Zero" of docs/a.md say?', 'What does the section "One" of docs/b.md say?',
        'What does the section "Two" of docs/b.md say?']
    assert len(first[2]["messages"][1]["content"]) == data.MAX_CHARS
    assert len(data.examples(2, tmp_path)) == 2


def test_batches_are_fixed_and_cycle():
    items = [{"id": n} for n in range(3)]
    assert data.batches(items, 2, 3) == [[{"id": 0}, {"id": 1}], [{"id": 2}, {"id": 0}], [{"id": 1}, {"id": 2}]]
    assert data.batches([], 2, 3) == []


def test_the_lora_seed_ignores_the_loader_prefix():
    peft = "base_model.model.model.layers.3.mlp.up_proj.lora_A.default.weight"
    other = "model.model.layers.3.mlp.up_proj.lora_A.default.weight"
    assert child.module_seed(peft, 42) == child.module_seed(other, 42) != child.module_seed(peft, 43)


def test_the_child_finds_the_engine_package_from_any_folder(tmp_path):
    """The bench runs the child with cwd = its work folder: lora_worker -> lora_ddp imports engine (found 2026-11-30)."""
    import subprocess
    import sys

    script = child.__file__
    probe = (f"import runpy, sys; sys.argv = ['x']; runpy.run_path({script!r}, run_name='probe'); "
             "import engine.domains.science.mlresearch.training.ddp_launch")
    done = subprocess.run([sys.executable, "-c", probe], cwd=tmp_path, capture_output=True, text=True,
                          env={"PATH": "/usr/bin:/bin", "PYTHONNOUSERSITE": "1"})
    assert done.returncode == 0, done.stderr[-800:]


def test_the_bench_reaches_a_plain_http_engine(monkeypatch):
    """An https call to a plain-http CarlEgid fails with an SSL error: the bench asks again over http."""
    import ssl
    import urllib.error

    bench = importlib.import_module("lora_backend_bench")
    asked = []

    class Answer:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return b'{"conversation_ids": ["c1"]}'

    def urlopen(request, timeout, context):
        asked.append(request.full_url)
        if request.full_url.startswith("https"):
            raise urllib.error.URLError(ssl.SSLError("WRONG_VERSION_NUMBER"))
        return Answer()
    monkeypatch.setattr(bench.urllib.request, "urlopen", urlopen)
    assert bench.chats_active() == ["c1"]
    assert asked == ["https://127.0.0.1:8780/api/chat-active/all", "http://127.0.0.1:8780/api/chat-active/all"]
