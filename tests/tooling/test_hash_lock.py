"""
scripts/dev/hash_lock.py: the hash-locked copies of requirements/*.lock.txt. Offline only (index answers saved as
JSON): the generated file parses the way pip reads it, carries every file hash of each release and exactly the pins of
its .lock.txt; the plain locks stay exact pins; any committed .hashes.txt matches its .lock.txt pin for pin.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

PROJECT = Path(__file__).resolve().parents[2]
SCRIPT = PROJECT / "scripts" / "dev" / "hash_lock.py"
# pins with no build for Windows: their marker makes pip skip them there (a `pip freeze` refresh drops it)
NOT_ON_WINDOWS = {"uvloop", "pysam"}
WINDOWS_MARKER = 'sys_platform != "win32"'


def _module():
    spec = importlib.util.spec_from_file_location("script_hash_lock", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _release(*digests: str) -> dict:
    return {"urls": [{"filename": f"f{i}.whl", "digests": {"sha256": d, "md5": "x"}} for i, d in enumerate(digests)]}


def test_generate_offline_parse_and_match(tmp_path, capsys):
    hl = _module()
    req, cache = tmp_path / "requirements", tmp_path / "cache"
    req.mkdir()
    cache.mkdir()
    (req / "demo.lock.txt").write_text("alpha==1.0\nbeta-pkg==2.3.post1\n", encoding="utf-8")
    a1, a2, b1 = "a" * 64, "1" * 64, "b" * 64
    (cache / "alpha-1.0.json").write_text(json.dumps(_release(a2, a1, a1)), encoding="utf-8")
    (cache / "beta-pkg-2.3.post1.json").write_text(json.dumps(_release(b1)), encoding="utf-8")
    assert hl.main(["--from-dir", str(cache), "--requirements", str(req)]) == 0
    text = (req / "demo.hashes.txt").read_text(encoding="utf-8")
    assert hl.parse_hashed(text) == {"alpha": ("1.0", [a2, a1]), "beta-pkg": ("2.3.post1", [b1])}
    assert "alpha==1.0 \\\n    --hash=sha256:" + a2 + " \\\n    --hash=sha256:" + a1 + "\n" in text
    assert "2 pins, 3 hashes" in capsys.readouterr().out


def test_marker_kept_from_lock_to_hashed_copy(tmp_path):
    hl = _module()
    req, cache = tmp_path / "requirements", tmp_path / "cache"
    req.mkdir()
    cache.mkdir()
    (req / "demo.lock.txt").write_text(f"alpha==1.0\nposix-only==0.2 ; {WINDOWS_MARKER}\n", encoding="utf-8")
    a1, p1 = "a" * 64, "c" * 64
    (cache / "alpha-1.0.json").write_text(json.dumps(_release(a1)), encoding="utf-8")
    (cache / "posix-only-0.2.json").write_text(json.dumps(_release(p1)), encoding="utf-8")
    assert hl.read_pins(req / "demo.lock.txt") == [("alpha", "1.0"), ("posix-only", "0.2")]
    assert hl.main(["--from-dir", str(cache), "--requirements", str(req)]) == 0
    text = (req / "demo.hashes.txt").read_text(encoding="utf-8")
    assert "alpha==1.0 \\\n    --hash=sha256:" + a1 + "\n" in text
    assert f"posix-only==0.2 ; {WINDOWS_MARKER} \\\n    --hash=sha256:" + p1 + "\n" in text
    assert hl.parse_hashed(text) == {"alpha": ("1.0", [a1]), "posix-only": ("0.2", [p1])}


def test_plan_without_fetch_touches_nothing(tmp_path, capsys, monkeypatch):
    hl = _module()
    (tmp_path / "demo.lock.txt").write_text("alpha==1.0\n", encoding="utf-8")
    monkeypatch.setattr(hl.urllib.request, "urlopen", lambda *a, **k: pytest.fail("network used"))
    assert hl.main(["--requirements", str(tmp_path)]) == 0
    assert "https://pypi.org/pypi/alpha/1.0/json" in capsys.readouterr().out
    assert not list(tmp_path.glob("*.hashes.txt"))


def test_malformed_inputs_refused():
    hl = _module()
    with pytest.raises(ValueError):
        hl.release_hashes({"urls": []})
    with pytest.raises(ValueError):
        hl.parse_hashed("alpha==1.0 \\\n")                       # a pin with no hash
    with pytest.raises(ValueError):
        hl.parse_hashed("alpha>=1.0 \\\n    --hash=sha256:" + "a" * 64 + "\n")
    with pytest.raises(ValueError):
        hl.parse_hashed("    --hash=sha256:" + "a" * 64 + "\n")
    with pytest.raises(ValueError):
        hl.parse_hashed("alpha==1.0 ; \\\n    --hash=sha256:" + "a" * 64 + "\n")   # an empty marker


def test_repository_locks_are_exact_pins_and_hashed_copies_match():
    hl = _module()
    locks = sorted((PROJECT / "requirements").glob("*.lock.txt"))
    assert locks
    for lock in locks:
        pins = hl.read_pins(lock)
        assert len({name.lower() for name, _ in pins}) == len(pins), lock.name
        hashed = lock.with_name(lock.name.replace(".lock.txt", ".hashes.txt"))
        if hashed.exists():
            entries = hl.parse_hashed(hashed.read_text(encoding="utf-8"))
            assert {name: version for name, (version, _) in entries.items()} == dict(pins), hashed.name


def test_repository_pins_without_a_windows_build_keep_their_marker():
    hl = _module()
    for lock in sorted((PROJECT / "requirements").glob("*.lock.txt")):
        hashed = lock.with_name(lock.name.replace(".lock.txt", ".hashes.txt"))
        hashed_lines = hashed.read_text(encoding="utf-8").splitlines() if hashed.exists() else []
        for name, version, marker in hl.read_lock(lock):
            if name.lower() not in NOT_ON_WINDOWS:
                continue
            assert WINDOWS_MARKER in marker, f"{lock.name}: {name} lost its marker"
            if hashed_lines:
                assert f"{name}=={version} ; {marker} \\" in hashed_lines, f"{hashed.name}: {name} lost its marker"
