"""
The dataset import of UNS-3 (engine/domains/science/mlresearch/dataset_import): every record format detected and
converted, column mapping, row range, the deterministic split, the cache (hit, miss, edited output), the
never-overwrite rule, the report of malformed rows, documents as text rows, the tokenizer preview, and the folder
train_lora.py accepts. Everything runs on small files in tmp_path; nothing is downloaded.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from engine.domains.science.mlresearch.dataset_import import (
    ImportOptions,
    ImportOptionsError,
    ImportTargetError,
    import_dataset,
)
from tests.support.script_folders import add_script_folders


def _jsonl(path: Path, rows: list) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows), encoding="utf-8")
    return path


def _lines(folder: Path, name: str) -> list[dict]:
    return [json.loads(line) for line in (folder / name).read_text(encoding="utf-8").splitlines()]


def _all(folder: Path) -> list[dict]:
    return _lines(folder, "train.jsonl") + _lines(folder, "validation.jsonl")


@pytest.fixture
def src(tmp_path) -> Path:
    return tmp_path / "src"


@pytest.fixture
def root(tmp_path) -> Path:
    return tmp_path / "datasets"


# --------------------------------------------------------------------------- #
# Formats
# --------------------------------------------------------------------------- #

def test_alpaca_is_detected_and_input_joins_the_instruction(src, root):
    file = _jsonl(src / "a.jsonl", [{"instruction": f"Translate {i}", "input": "ciao", "output": f"hello {i}"}
                                    for i in range(10)])
    result = import_dataset(file, root=root)
    assert result.report["format"]["detected"] == "alpaca"
    first = sorted(_all(result.folder), key=lambda e: int(e["id"].split(":")[1]))[0]
    assert first["messages"] == [{"role": "user", "content": "Translate 0\n\nciao"},
                                 {"role": "assistant", "content": "hello 0"}]


def test_sharegpt_roles_are_mapped(src, root):
    turns = [{"from": "system", "value": "Be brief."}, {"from": "human", "value": "Hi"}, {"from": "gpt", "value": "Hello"}]
    result = import_dataset(_jsonl(src / "s.jsonl", [{"conversations": turns}] * 1), root=root)
    assert result.report["format"]["detected"] == "sharegpt"
    assert [m["role"] for m in _all(result.folder)[0]["messages"]] == ["system", "user", "assistant"]


def test_openai_messages_keep_tools_and_join_text_parts(src, root):
    row = {"messages": [{"role": "user", "content": [{"type": "text", "text": "Look"}, {"type": "image_url"}]},
                        {"role": "assistant", "content": "A cat"}], "tools": [{"type": "function"}]}
    result = import_dataset(_jsonl(src / "m.jsonl", [row]), root=root)
    example = _all(result.folder)[0]
    assert result.report["format"]["detected"] == "messages"
    assert example["messages"][0]["content"] == "Look" and example["tools"] == [{"type": "function"}]


def test_prompt_response_csv_with_a_system_prompt(src, root):
    src.mkdir()
    with (src / "qa.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(["question", "answer"])
        writer.writerows([[f"q{i}?", f"a{i}"] for i in range(5)])
    result = import_dataset(src / "qa.csv", ImportOptions(system_prompt="You answer quizzes."), root=root)
    assert result.report["format"]["detected"] == "prompt_response"
    assert all(e["messages"][0] == {"role": "system", "content": "You answer quizzes."} for e in _all(result.folder))


def test_text_column_becomes_text_rows_with_the_warning(src, root):
    result = import_dataset(_jsonl(src / "t.jsonl", [{"text": f"Paragraph {i}."} for i in range(4)]), root=root)
    assert result.report["format"]["kind"] == "text"
    assert all(set(e) == {"id", "text"} for e in _all(result.folder))
    assert any("continued pre-training" in w for w in result.report["warnings"])


def test_documents_become_text_chunks_and_never_question_answer_pairs(src, root):
    from docx import Document

    from tests.support.samples.academic_samples import make_pdf

    src.mkdir()
    make_pdf(src / "manual.pdf", ["First page of the manual.", "Second page explains the valves."])
    document = Document()
    document.add_paragraph("A Word paragraph about pumps. " * 30)
    document.save(src / "notes.docx")
    (src / "readme.md").write_text("# Title\n\n" + "Markdown sentence. " * 50, encoding="utf-8")
    (src / "plain.txt").write_text("Plain text line.\n" * 20, encoding="utf-8")
    result = import_dataset(src, ImportOptions(chunk_chars=300, validation_ratio=0), root=root)
    rows = _all(result.folder)
    assert result.report["format"] == {**result.report["format"], "detected": "text", "kind": "text"}
    assert {e["id"].split(":")[0] for e in rows} == {"manual.pdf", "notes.docx", "readme.md", "plain.txt"}
    assert all(len(e["text"]) <= 300 and "messages" not in e for e in rows)
    assert "valves" in " ".join(e["text"] for e in rows)


def test_a_record_layout_nobody_recognises_asks_for_a_mapping(src, root):
    with pytest.raises(ImportOptionsError, match="mapping"):
        import_dataset(_jsonl(src / "x.jsonl", [{"foo": 1, "bar": 2}]), root=root, dry_run=True)


# --------------------------------------------------------------------------- #
# Mapping, range, split
# --------------------------------------------------------------------------- #

def test_column_mapping_to_chat_roles_and_to_alpaca(src, root):
    rows = [{"ctx": "sys", "ask": f"Q{i}", "reply": f"R{i}", "extra": "x"} for i in range(6)]
    file = _jsonl(src / "c.jsonl", rows)
    chat = import_dataset(file, ImportOptions(mapping={"system": "ctx", "user": "ask", "assistant": "reply"}),
                          root=root, dry_run=True)
    assert chat.report["format"]["detected"] == "prompt_response" and chat.report["rows"]["kept"] == 6
    alpaca = import_dataset(file, ImportOptions(mapping={"instruction": "ask", "input": "extra", "output": "reply"}),
                            out=root / "alpaca")
    assert _all(alpaca.folder)[0]["messages"][0]["content"].endswith("\n\nx")
    with pytest.raises(ImportOptionsError, match="not in the records"):
        import_dataset(file, ImportOptions(mapping={"user": "nope", "assistant": "reply"}), root=root, dry_run=True)
    with pytest.raises(ImportOptionsError, match="means format"):
        ImportOptions(format="sharegpt", mapping={"user": "ask", "assistant": "reply"}).check()


def test_row_range_reads_only_what_is_asked(src, root):
    file = _jsonl(src / "r.jsonl", [{"prompt": f"p{i}", "response": f"r{i}"} for i in range(100)])
    result = import_dataset(file, ImportOptions(start=10, end=20), root=root)
    rows = result.report["rows"]
    assert (rows["read"], rows["before_start"], rows["kept"], rows["stopped_at_range_end"]) == (20, 10, 10, True)
    assert sorted(int(e["id"].split(":")[1]) for e in _all(result.folder)) == list(range(11, 21))


def test_split_is_deterministic_seeded_and_keeps_exact_copies_together(src, root):
    rows = [{"prompt": f"p{i}", "response": f"r{i}"} for i in range(400)] + [{"prompt": "p7", "response": "r7"}] * 3
    file = _jsonl(src / "d.jsonl", rows)
    first = import_dataset(file, ImportOptions(validation_ratio=0.2), out=root / "one")
    again = import_dataset(file, ImportOptions(validation_ratio=0.2), out=root / "two")
    other = import_dataset(file, ImportOptions(validation_ratio=0.2, seed=7), out=root / "three")
    assert (first.folder / "validation.jsonl").read_bytes() == (again.folder / "validation.jsonl").read_bytes()
    assert (first.folder / "validation.jsonl").read_bytes() != (other.folder / "validation.jsonl").read_bytes()
    assert 50 < first.report["splits"]["validation"] < 115
    copies = {split for split in ("train", "validation") for e in _lines(first.folder, f"{split}.jsonl")
              if e["messages"][0]["content"] == "p7"}
    assert len(copies) == 1 and first.report["dedupe"]["exact_found"] == 3


def test_given_train_validation_files_keep_their_split_and_test_stays_out(src, root):
    pair = lambda i: {"prompt": f"p{i}", "response": f"r{i}"}             # noqa: E731
    _jsonl(src / "train.jsonl", [pair(i) for i in range(8)])
    _jsonl(src / "validation.jsonl", [pair(i) for i in range(8, 10)])
    _jsonl(src / "test.jsonl", [pair(i) for i in range(10, 12)])
    result = import_dataset(src, root=root)
    assert (result.report["splits"]["train"], result.report["splits"]["validation"]) == (8, 2)
    assert [Path(item["path"]).name for item in result.report["left_out"]] == ["test.jsonl"]


def test_a_tiny_dataset_still_gets_one_validation_row(src, root):
    result = import_dataset(_jsonl(src / "t.jsonl", [{"prompt": "a", "response": "b"}, {"prompt": "c", "response": "d"}]),
                            root=root)
    assert (result.report["splits"]["train"], result.report["splits"]["validation"]) == (1, 1)
    assert len(_lines(result.folder, "validation.jsonl")) == 1


# --------------------------------------------------------------------------- #
# Report of bad rows, duplicates
# --------------------------------------------------------------------------- #

def test_malformed_rows_are_reported_with_their_reason(src, root):
    rows = [{"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "hey"}]},
            "{not json",
            {"messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "  "}]},
            {"messages": [{"role": "assistant", "content": "first"}, {"role": "user", "content": "x"}]},
            {"messages": [{"role": "user", "content": "a"}, {"role": "user", "content": "b"},
                          {"role": "assistant", "content": "c"}]},
            {"messages": [{"role": "wizard", "content": "a"}]}]
    report = import_dataset(_jsonl(src / "bad.jsonl", rows), root=root, dry_run=True).report["rows"]
    reasons = report["dropped_by_reason"]
    assert report["kept"] == 1 and report["empty_turns"] == 1 and report["role_order_errors"] == 2
    assert reasons["malformed line: invalid JSON"]["examples"] == [{"source": "bad.jsonl", "line": 2}]
    assert set(reasons) >= {"empty turn", "role order: the first turn is not the user's",
                            "role order: two user turns in a row", "unknown role 'wizard'"}


def test_duplicates_are_reported_and_dropped_only_when_asked(src, root):
    long = "the pump of the north well is checked every week by the operator on duty " * 3
    rows = [{"prompt": f"q{i}", "response": f"answer number {i} " * 5} for i in range(30)]
    rows += [{"prompt": "q1", "response": "answer number 1 " * 5},
             {"prompt": "near", "response": long}, {"prompt": "near", "response": long + "today"}]
    file = _jsonl(src / "dup.jsonl", rows)
    report = import_dataset(file, root=root, dry_run=True).report
    assert report["rows"]["kept"] == 33
    assert (report["dedupe"]["exact_found"], report["dedupe"]["near_found"]) == (1, 1)
    dropped = import_dataset(file, ImportOptions(dedupe="near"), out=root / "near").report
    assert dropped["rows"]["kept"] == 31 and set(dropped["rows"]["dropped_by_reason"]) == {"exact duplicate",
                                                                                          "near duplicate"}


def test_the_near_index_finds_what_datasets_leakage_finds():
    import random

    from engine.domains.science.mlresearch import datasets
    from engine.domains.science.mlresearch.dataset_import import dedupe, near_index

    rng = random.Random(5)
    words = [f"word{i}" for i in range(800)] + ["è", "日本"]
    texts = ["", "ab", "abcde"] + [" ".join(rng.choices(words, k=rng.randint(1, 60))) for _ in range(400)]
    for text in texts[3:80]:
        changed = text.split()
        changed[rng.randrange(len(changed))] = "changed"
        texts.append(" ".join(changed))
    norms = [dedupe.normalised(t) for t in texts]
    batch = near_index.signatures(norms)
    assert all((batch[i] == near_index.signature(near_index.shingles(n))).all() for i, n in enumerate(norms))
    index = near_index.NearIndex(0.8)
    for norm in norms:
        index.add(norm)
    leak = datasets.leakage({"all": [{"text": t} for t in texts]}, fields=["text"], threshold=0.8)
    assert len(index.pairs()) == leak["within"]["all"]["near_duplicate_pairs"] > 0
    index.close()


def test_the_empty_bins_of_every_row_are_filled_at_once_as_row_by_row():
    """PERF-12: _densify_rows (one pass over a batch) gives _densify's values for every row, empty rows included."""
    import numpy as np

    from engine.domains.science.mlresearch.dataset_import import near_index

    rng = np.random.default_rng(12)
    values = rng.integers(0, 1 << 58, size=(400, near_index.BINS), dtype=np.uint64)
    for row, share in enumerate(rng.random(400)):
        values[row, rng.random(near_index.BINS) < share] = near_index.EMPTY     # from no bin empty to all empty
    values[0], values[1] = near_index.EMPTY, values[2]
    expected = np.array([near_index._densify(row.copy()) for row in values])
    assert np.array_equal(near_index._densify_rows(values.copy()), expected)


# --------------------------------------------------------------------------- #
# Cache, output folder safety
# --------------------------------------------------------------------------- #

def test_cache_hit_miss_and_an_edited_output(src, root):
    file = _jsonl(src / "c.jsonl", [{"prompt": f"p{i}", "response": f"r{i}"} for i in range(50)])
    first = import_dataset(file, root=root)
    hit = import_dataset(file, root=root)
    assert hit.cached and not hit.written and hit.folder == first.folder
    copy = import_dataset(file, root=root, out=root.parent / "elsewhere")
    assert copy.cached and copy.written and (copy.folder / "train.jsonl").read_bytes() == \
        (first.folder / "train.jsonl").read_bytes()
    assert not import_dataset(file, ImportOptions(seed=3), root=root).cached          # other options
    for folder in (first.folder, copy.folder):                                         # both edited by hand
        with (folder / "train.jsonl").open("a", encoding="utf-8") as handle:
            handle.write('{"id": "by hand"}\n')
        if folder == first.folder:
            assert import_dataset(file, root=root).folder == copy.folder               # the unchanged copy
    redo = import_dataset(file, root=root)
    assert not redo.cached and redo.folder.name == first.folder.name + "-2"            # converted again, beside
    assert (first.folder / "train.jsonl").read_text(encoding="utf-8").endswith('"by hand"}\n')   # left as it was
    _jsonl(file, [{"prompt": f"p{i}", "response": f"changed {i}"} for i in range(50)])
    changed = import_dataset(file, root=root)
    assert not changed.cached and changed.report["import_key"] != first.report["import_key"]


def test_an_existing_folder_is_never_written_into(src, root, tmp_path):
    file = _jsonl(src / "c.jsonl", [{"prompt": "p", "response": "r"}])
    existing = tmp_path / "mine"
    existing.mkdir()
    (existing / "keep.txt").write_text("precious", encoding="utf-8")
    with pytest.raises(ImportTargetError, match="exists"):
        import_dataset(file, out=existing)
    assert [p.name for p in existing.iterdir()] == ["keep.txt"]
    with pytest.raises(ImportTargetError, match="inside the source folder"):
        import_dataset(file, out=src / "converted")
    assert import_dataset(file, out=src / "converted", allow_inside_source=True).written
    with pytest.raises(ImportTargetError, match="say where"):
        import_dataset(file)


def test_dry_run_writes_nothing(src, root):
    file = _jsonl(src / "c.jsonl", [{"prompt": "p", "response": "r"}])
    result = import_dataset(file, root=root, dry_run=True)
    assert result.folder is None and result.report["dry_run"] and not root.exists()


# --------------------------------------------------------------------------- #
# Token preview, training compatibility, CLI
# --------------------------------------------------------------------------- #

def _tiny_model_folder(folder: Path) -> Path:
    """A local tokenizer (word level, built here) with a chat template: no download."""
    from tokenizers import Tokenizer, models, pre_tokenizers

    folder.mkdir(parents=True)
    vocabulary = {"[UNK]": 0, "<s>": 1, "<|user|>": 2, "<|assistant|>": 3}
    for word in "hello world how are you fine thanks".split():
        vocabulary[word] = len(vocabulary)
    tokenizer = Tokenizer(models.WordLevel(vocabulary, unk_token="[UNK]"))
    tokenizer.pre_tokenizer = pre_tokenizers.Whitespace()
    tokenizer.add_special_tokens(["<s>", "<|user|>", "<|assistant|>"])
    tokenizer.save(str(folder / "tokenizer.json"))
    template = ("{{ bos_token }}{% for m in messages %}<|{{ m['role'] }}|> {{ m['content'] }} {% endfor %}")
    (folder / "tokenizer_config.json").write_text(json.dumps({"chat_template": template, "bos_token": "<s>"}),
                                                  encoding="utf-8")
    return folder


def test_token_preview_uses_the_local_tokenizer_and_its_template(src, root, tmp_path):
    model = _tiny_model_folder(tmp_path / "model")
    rows = [{"prompt": "hello world", "response": "fine thanks"}, {"prompt": "how are you " * 10, "response": "fine"}]
    file = _jsonl(src / "t.jsonl", rows)
    tokens = import_dataset(file, ImportOptions(tokenizer=str(model), max_seq=20), root=root, dry_run=True)
    tokens = tokens.report["tokens"]
    assert tokens["exact"] and "chat template" in tokens["method"]
    assert (tokens["min"], tokens["max"], tokens["over_max_seq_total"]) == (7, 34, 1)  # <s> <|user|> 2 <|assistant|> 2
    estimate = import_dataset(file, root=root, dry_run=True).report["tokens"]
    assert not estimate["exact"] and estimate["method"].startswith("estimate")


def test_the_folder_is_what_train_lora_trains_on(src, root):
    add_script_folders("training")
    from trajectory_dataset import confirm_sample, sample_unread

    from engine.domains.science.mlresearch import load_train_lora

    file = _jsonl(src / "c.jsonl", [{"prompt": f"p{i}", "response": f"r{i}"} for i in range(40)])
    folder = import_dataset(file, root=root).folder
    assert "never confirmed" in sample_unread(folder)                       # the owner reads sample.md first
    confirm_sample(folder)
    assert sample_unread(folder) == ""
    facts = load_train_lora().dataset_facts(folder)
    assert facts.train + facts.validation == 40
    assert {p.name for p in folder.iterdir()} == {"train.jsonl", "validation.jsonl", "sample.md", "DATASET_CARD.md",
                                                 "manifest.json", "import_report.json", "sample_read.json"}


def test_cli_dry_run_prints_the_report(src, root, capsys):
    add_script_folders("training")
    import import_dataset as cli

    file = _jsonl(src / "c.jsonl", [{"instruction": "i", "output": "o"}])
    assert cli.main([str(file), "--root", str(root), "--dry-run", "--arrow-python", "none"]) == 0
    out = capsys.readouterr().out
    assert "Format: alpaca" in out and "Dry run: nothing written." in out and not root.exists()
    assert cli.main([str(file), "--root", str(root), "--map", "user"]) == 2
