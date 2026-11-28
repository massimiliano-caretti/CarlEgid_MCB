"""
Snap / root installs: the server environment is not readable, so the KV cache type is read from the command line
of the model runner started by `ollama serve` (readable by everyone). Live case 2026-10-06: q8_0 applied with
`snap set`, but the planner kept assuming a 16-bit cache (half the context it could use).
"""

from pathlib import Path

from engine.llm.residency import ollama_tuning


def fake_proc(tmp_path: Path, processes: dict[int, tuple[int, list[str]]]) -> Path:
    for pid, (ppid, argv) in processes.items():
        folder = tmp_path / str(pid)
        folder.mkdir()
        (folder / "cmdline").write_bytes(b"\0".join(a.encode() for a in argv) + b"\0")
        (folder / "stat").write_text(f"{pid} (llama server) S {ppid} 1 1 0")
    return tmp_path


def test_runner_flags_of_the_server_child_are_read(tmp_path, monkeypatch):
    proc = fake_proc(tmp_path, {
        100: (1, ["/snap/ollama/137/bin/ollama", "serve"]),
        200: (100, ["/snap/ollama/lib/llama-server", "--model", "m", "--cache-type-k", "q8_0", "--flash-attn", "auto"]),
        300: (1, ["/home/me/llama-server", "--cache-type-k", "q4_0"]),          # the user's own server: ignored
    })
    real_path = Path
    monkeypatch.setattr(ollama_tuning, "Path", lambda p="": real_path(str(p).replace("/proc", str(proc), 1)))
    assert ollama_tuning._runner_environment(100) == {"OLLAMA_KV_CACHE_TYPE": "q8_0", "OLLAMA_FLASH_ATTENTION": "1"}
    assert ollama_tuning._runner_environment(999) is None


def test_no_runner_means_unknown(tmp_path, monkeypatch):
    proc = fake_proc(tmp_path, {100: (1, ["/usr/bin/ollama", "serve"])})
    real_path = Path
    monkeypatch.setattr(ollama_tuning, "Path", lambda p="": real_path(str(p).replace("/proc", str(proc), 1)))
    assert ollama_tuning._runner_environment(100) is None
