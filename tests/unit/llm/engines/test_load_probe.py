"""
RT-5: the operating-system readers of a model load (engine/llm/engines/load_probe.py), on small scratch files and a
fake /proc tree: the page-cache residency is sampled in a bounded number of windows and tells a dropped file from a
read one (cachestat and mincore alike), the process counters and the memory state are read as the kernel writes them
and a missing fact stays None.
"""

from __future__ import annotations

import os

import pytest

from engine.llm.engines import load_probe


def scratch(tmp_path, mb: int = 8, name: str = "weights.gguf"):
    path = tmp_path / name
    path.write_bytes(os.urandom(mb << 20))
    return path


def drop(path) -> None:
    """The file's clean pages out of the page cache (what a long time without reading it does)."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    finally:
        os.close(fd)


def read_all(path) -> None:
    with open(path, "rb") as handle:
        while handle.read(1 << 20):
            pass


@pytest.mark.parametrize("cachestat", [True, False])
def test_residency_tells_a_dropped_file_from_a_read_one(tmp_path, cachestat):
    path = scratch(tmp_path)
    drop(path)
    cold = load_probe.residency([str(path)], use_cachestat=cachestat)
    if cold.cached_share and cold.cached_share > 0.5:
        pytest.skip("the scratch folder keeps every page in memory (tmpfs): run with --basetemp on a disk")
    read_all(path)
    warm = load_probe.residency([str(path)], use_cachestat=cachestat)
    assert cold.cached_share < 0.2 and warm.cached_share > 0.9
    assert warm.bytes == 8 << 20 and warm.files == 1 and warm.sampled_bytes == 8 << 20
    assert warm.method == ("cachestat" if cachestat and cold.method == "cachestat" else "mincore")
    if warm.method == "mincore":
        assert warm.evicted_share is None                # only cachestat knows the evicted pages


def test_the_windows_bound_the_cost_whatever_the_size():
    assert load_probe.windows(0) == []
    small = load_probe.windows(5 << 20)                  # under WINDOWS * WINDOW_BYTES: the whole file
    assert small == [(0, 2 << 20), (2 << 20, 2 << 20), (4 << 20, 1 << 20)]
    big = load_probe.windows(18 << 30)                   # an 18 GB GGUF
    assert len(big) == load_probe.WINDOWS and all(length == load_probe.WINDOW_BYTES for _, length in big)
    assert all(offset % 4096 == 0 for offset, _ in big)
    assert big[0][0] == 0 and big[-1][0] + big[-1][1] <= 18 << 30 and big[-1][0] > (17 << 30)


def test_residency_counts_several_files_once_and_skips_the_unreadable(tmp_path):
    first, second = scratch(tmp_path, 2, "a.gguf"), scratch(tmp_path, 1, "b.gguf")
    found = load_probe.residency([str(first), str(second), str(first), str(tmp_path / "missing.gguf"), ""])
    assert found.files == 2 and found.bytes == 3 << 20 and found.cost_us > 0
    assert found.to_dict()["files"] == 2
    assert load_probe.residency([str(tmp_path / "missing.gguf")]).cached_share is None


def fake_proc(tmp_path, pid: int, *, read_bytes: int, rchar: int, majflt: int, pgrp: int) -> None:
    folder = tmp_path / "proc" / str(pid)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "io").write_text(f"rchar: {rchar}\nwchar: 0\nsyscr: 1\nsyscw: 0\nread_bytes: {read_bytes}\n"
                               "write_bytes: 0\ncancelled_write_bytes: 0\n")
    # pid (comm with a space) state ppid pgrp session tty tpgid flags minflt cminflt majflt ...
    (folder / "stat").write_text(f"{pid} (llama server) S 1 {pgrp} {pgrp} 0 -1 4194560 100 0 {majflt} 0 5 6 0 0\n")


def test_process_counters_are_summed_over_the_pids_still_there(tmp_path):
    fake_proc(tmp_path, 10, read_bytes=4096, rchar=9000, majflt=7, pgrp=10)
    fake_proc(tmp_path, 11, read_bytes=1000, rchar=1, majflt=3, pgrp=10)
    fake_proc(tmp_path, 12, read_bytes=5, rchar=5, majflt=5, pgrp=99)
    root = str(tmp_path / "proc")
    assert load_probe.process([10, 11, 404], root) == {"read_bytes": 5096, "rchar": 9001, "majflt": 10}
    assert load_probe.process([404], root) is None
    assert load_probe.group(10, root) == [10, 11]
    assert load_probe.group(10, str(tmp_path / "nowhere")) == [10]


def test_memory_state_and_pressure(tmp_path):
    root = tmp_path / "proc"
    (root / "pressure").mkdir(parents=True)
    (root / "meminfo").write_text("MemTotal: 64000000 kB\nMemAvailable: 41943040 kB\nSwapFree: 1048576 kB\n")
    (root / "pressure" / "memory").write_text("some avg10=2.50 avg60=0.00 avg300=0.00 total=285730944\n"
                                              "full avg10=0.00 avg60=0.00 avg300=0.00 total=1000000\n")
    found = load_probe.memory(str(root))
    assert found == {"available_mb": 40960.0, "swap_free_mb": 1024.0, "stall_some_s": 285.730944,
                     "stall_full_s": 1.0, "pressure_avg10": 2.5}
    assert set(load_probe.memory(str(tmp_path / "none")).values()) == {None}


def test_the_real_machine_answers():
    """This computer's own /proc: every fact present (Linux), read in well under a millisecond each."""
    if not os.path.exists("/proc/self/io"):
        pytest.skip("no /proc")
    assert load_probe.process([os.getpid()])["rchar"] > 0
    assert load_probe.memory()["available_mb"] > 0


def test_each_file_counts_as_the_bytes_it_is(tmp_path):
    """A cached 8 MB model and its dropped 2 MB draft: 80% of the weights are cached, not 50% (equal windows each)."""
    model, draft = scratch(tmp_path, 8, "model.gguf"), scratch(tmp_path, 2, "draft.gguf")
    drop(draft)
    read_all(model)
    if (load_probe.residency([str(draft)]).cached_share or 0) > 0.5:
        pytest.skip("the scratch folder keeps every page in memory (tmpfs): run with --basetemp on a disk")
    assert load_probe.residency([str(model), str(draft)]).cached_share == pytest.approx(0.8, abs=0.05)
