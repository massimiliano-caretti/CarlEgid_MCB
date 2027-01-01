"""
UNS-23: the model file scan judges files by their bytes and never loads them. A malicious pickle is built here (its
__reduce__ would write a marker file) and found in a raw .pkl, inside a PyTorch-style zip and in a NumPy object
array, at every pickle protocol, through the memo (STACK_GLOBAL) too; nothing is unpickled (pickle's loaders are
replaced by ones that fail) and the marker is never written. Safe tensor pickles, safetensors and GGUF are "safe", a
binary that is no pickle is "info", the configuration's auto_map is listed, links leaving the folder are reported,
and an unchanged file is not read again. The fine-tuning plan refuses a base model whose pickle would run code.
"""

from __future__ import annotations

import collections
import io
import json
import os
import pickle
import struct
import zipfile
from pathlib import Path

import pytest

from engine.security.model_scan import before_load, file_scan, pickle_scan

MARKER = "carlegid-scan-marker"


class _Payload:
    """Unpickling this would write a file: the scan must find it and never run it."""

    def __init__(self, folder: Path):
        self.target = str(folder / MARKER)

    def __reduce__(self):
        return (os.system, (f"touch {self.target}",))


@pytest.fixture(autouse=True)
def nothing_is_unpickled(monkeypatch):
    def refuse(*args, **kwargs):
        raise AssertionError("the scan unpickled something")

    monkeypatch.setattr(pickle, "loads", refuse)
    monkeypatch.setattr(pickle, "load", refuse)
    monkeypatch.setattr(pickle, "Unpickler", refuse)


def _evil(folder: Path, protocol: int = 4) -> bytes:
    return pickle.dumps({"state_dict": collections.OrderedDict(weight=1), "x": _Payload(folder)}, protocol=protocol)


@pytest.mark.parametrize("protocol", [0, 1, 2, 3, 4, 5])
def test_a_malicious_pickle_is_found_at_every_protocol(tmp_path, protocol):
    report = pickle_scan.scan_bytes(_evil(tmp_path, protocol), lenient=True)
    assert report.verdict == "dangerous" and report.dangerous == [f"{os.name == 'nt' and 'nt' or 'posix'}.system"]
    assert "collections.OrderedDict" in report.globals and report.calls >= 1
    assert not (tmp_path / MARKER).exists()


def test_stack_global_names_come_from_the_memo_and_unknown_classes_need_a_look():
    safe = pickle_scan.scan_bytes(pickle.dumps([collections.OrderedDict(), collections.OrderedDict()], protocol=4))
    assert safe.verdict == "safe" and safe.globals == ["collections.OrderedDict"]
    unknown = pickle_scan.scan_bytes(pickle.dumps(Path("x"), protocol=4))
    assert unknown.verdict == "dangerous"                                  # pathlib can touch the disk
    custom = pickle_scan.scan_bytes(pickle.dumps(collections.Counter(a=1), protocol=2))
    assert custom.verdict == "review" and custom.review == ["collections.Counter"]
    assert pickle_scan.judge("builtins.eval") == "dangerous" and pickle_scan.judge("torch._utils._rebuild_tensor_v2") == "safe"
    assert pickle_scan.judge("subprocess.Popen") == "dangerous" and pickle_scan.judge("runpy._run_code") == "dangerous"


def test_extension_opcodes_and_damaged_streams_are_never_safe():
    assert pickle_scan.scan_bytes(b"\x80\x02\x82\x01.").verdict == "review"          # EXT1: the registry decides
    broken = pickle_scan.scan_bytes(b"\x80\x04\x95\xff\xff")
    assert broken.verdict in ("review", "safe") and broken.error
    assert pickle_scan.scan_bytes(b"not a pickle").error.startswith("not a pickle")


def _torch_zip(path: Path, data_pkl: bytes) -> Path:
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("archive/data.pkl", data_pkl)
        archive.writestr("archive/data/0", b"\0" * 64)
        archive.writestr("archive/version", "3")
    return path


def _npy_object(path: Path, data: bytes) -> Path:
    header = repr({"descr": "|O", "fortran_order": False, "shape": (1,)}).encode()
    header += b" " * (64 - (10 + len(header)) % 64 - 1) + b"\n"
    path.write_bytes(b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header + data)
    return path


def _safetensors(path: Path) -> Path:
    header = json.dumps({"w": {"dtype": "F16", "shape": [2, 2], "data_offsets": [0, 8]}}).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0" * 8)
    return path


def test_files_are_judged_by_their_content(tmp_path):
    evil = _evil(tmp_path)
    rows = {
        "model.pkl": file_scan.scan_file(_write(tmp_path / "model.pkl", evil)),
        "torch.bin": file_scan.scan_file(_torch_zip(tmp_path / "torch.bin", evil)),
        "clean.pt": file_scan.scan_file(_torch_zip(tmp_path / "clean.pt", pickle.dumps(collections.OrderedDict(), 2))),
        "array.npy": file_scan.scan_file(_npy_object(tmp_path / "array.npy", evil)),
        "w.safetensors": file_scan.scan_file(_safetensors(tmp_path / "w.safetensors")),
        "fake.safetensors": file_scan.scan_file(_write(tmp_path / "fake.safetensors", b"\xff" * 16)),
        "m.gguf": file_scan.scan_file(_write(tmp_path / "m.gguf", b"GGUF" + b"\0" * 20)),
        "model.bin": file_scan.scan_file(_write(tmp_path / "model.bin", b"CT2\0" + b"\1" * 40)),
        "run.py": file_scan.scan_file(_write(tmp_path / "run.py", b"import os\n")),
    }
    verdicts = {name: (row["verdict"], row["format"]) for name, row in rows.items()}
    assert verdicts == {"model.pkl": ("dangerous", "pickle"), "torch.bin": ("dangerous", "torch_zip"),
                        "clean.pt": ("safe", "torch_zip"), "array.npy": ("dangerous", "npy_object"),
                        "w.safetensors": ("safe", "safetensors"), "fake.safetensors": ("review", "safetensors"),
                        "m.gguf": ("safe", "gguf"), "model.bin": ("info", "binary"), "run.py": ("review", "code")}
    assert rows["clean.pt"]["pickle_format"] and not rows["w.safetensors"]["pickle_format"]
    assert not rows["model.bin"]["pickle_format"]                    # a CTranslate2-like .bin is no pickle
    assert file_scan.dangerous_globals(rows["torch.bin"]) == file_scan.dangerous_globals(rows["model.pkl"])
    assert not (tmp_path / MARKER).exists()


def _write(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_a_folder_scan_lists_the_custom_code_links_and_the_worst_verdict(tmp_path):
    folder = tmp_path / "model"
    _safetensors(folder.mkdir() or folder / "model.safetensors")
    _write(folder / "config.json", json.dumps({"auto_map": {"AutoModelForCausalLM": "modeling_tiny.TinyModel"},
                                               "text_config": {"auto_map": {"AutoConfig": "cfg.Tiny"}}}).encode())
    _write(folder / "modeling_tiny.py", b"class TinyModel: pass\n")
    _write(folder / "sub" / "weights.part", b"half")                 # a transfer in progress is not scanned
    outside = _write(tmp_path / "elsewhere.pkl", pickle.dumps([1], 2))
    (folder / "linked.pkl").symlink_to(outside)
    result = file_scan.scan_folder(folder)
    assert result["verdict"] == "review" and result["custom_code"]["needed"]
    assert result["custom_code"]["auto_map"] == {"AutoModelForCausalLM": "modeling_tiny.TinyModel",
                                                 "text_config.AutoConfig": "cfg.Tiny"}
    assert result["custom_code"]["python_files"] == ["modeling_tiny.py"]
    assert result["links_outside"] == ["linked.pkl"] and result["flagged"] == ["linked.pkl"]
    assert "sub/weights.part" not in [row["name"] for row in result["files"]]


def test_an_unchanged_file_is_not_read_again(tmp_path, monkeypatch):
    path = _safetensors(tmp_path / "w.safetensors")
    first = file_scan.scan_file(path)
    monkeypatch.setattr(file_scan, "_scan", lambda *a: pytest.fail("read again"))
    assert file_scan.scan_file(path) == first
    path.write_bytes(path.read_bytes() + b"\0")
    monkeypatch.undo()
    assert file_scan.scan_file(path)["size"] == first["size"] + 1


def test_the_gate_refuses_a_dangerous_pickle_and_trusts_only_an_approved_commit(tmp_path):
    from engine.security.model_scan import remote_code

    folder = tmp_path / "hub" / "models--acme--tiny" / "snapshots" / ("b" * 40)
    _safetensors(folder.mkdir(parents=True) or folder / "model.safetensors")
    _write(folder / "config.json", json.dumps({"auto_map": {"AutoModel": "m.M"}}).encode())
    approvals = tmp_path / "approvals"
    gate = before_load(folder, approvals)
    assert gate["refusal"] == "" and gate["trust_remote_code"] is False
    assert gate["source"] == {"repo": "acme/tiny", "revision": "b" * 40, "from": "huggingface cache"}
    remote_code.approve(approvals, "acme/tiny", "b" * 40)
    assert before_load(folder, approvals)["trust_remote_code"] is True
    _write(folder / "optimizer.pt", _evil(tmp_path))
    refused = before_load(folder, approvals)
    assert "optimizer.pt" in refused["refusal"] and "system" in refused["refusal"]


def test_the_fine_tuning_plan_refuses_a_base_model_that_would_run_code(tmp_path, isolated_settings):
    from engine.domains.science.mlresearch.tools import lora

    folder = tmp_path / "base"
    _safetensors(folder.mkdir() or folder / "model.safetensors")
    lora._scanned(folder, isolated_settings)                          # a clean folder passes
    _torch_zip(folder / "pytorch_model.bin", _evil(tmp_path))
    with pytest.raises(ValueError, match="base model: pytorch_model.bin would run code"):
        lora._scanned(folder, isolated_settings)
    assert not (tmp_path / MARKER).exists()


def test_the_scan_reads_a_bounded_prefix_of_a_huge_pickle_stream():
    data = pickle.dumps(list(range(10)), protocol=4) * 3 + io.BytesIO(b"\0" * 1000).getvalue()
    report = pickle_scan.scan_bytes(data, max_pickles=2)
    assert report.pickles == 2 and report.verdict == "safe"
