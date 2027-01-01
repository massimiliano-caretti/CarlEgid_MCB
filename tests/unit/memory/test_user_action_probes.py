"""
Done-detectors of "To do for you" beyond Ollama tuning / PATH / paths (engine/memory/user_actions/probes.py) and the
checks inferred from an item's command (infer.py): a package in a named or path environment (dist-info and conda-meta),
a file with its expected text, a kernel setting (/proc/sys), a CarlEgid setting, a running systemd service (cgroup v2),
a pulled Ollama model (manifest store); every probe on fake trees under tmp_path; the listing and the turn note show
the reason; an unknown platform gives None (not a false "not done").
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from engine.memory import user_actions as ua
from engine.memory.user_actions import probes
from engine.memory.user_actions.infer import first_package


def test_inferred_checks_of_common_commands():
    infer = ua.infer_check
    assert infer("pip install -U 'requests[socks]>=2'") == {"kind": "python_package", "name": "requests"}
    assert infer("conda activate chatbot_llm && pip install pyreadstat") == {
        "kind": "python_package", "name": "pyreadstat", "env": "chatbot_llm"}
    assert infer("~/miniforge3/envs/tools/bin/python -m pip install rawpy") == {
        "kind": "python_package", "name": "rawpy", "env": "~/miniforge3/envs/tools"}
    assert infer("conda install -n carlegid_tools -c conda-forge lilypond -y") == {
        "kind": "python_package", "name": "lilypond", "env": "carlegid_tools"}
    assert infer("conda run -n lab python -m pip install numpy") == {"kind": "python_package", "name": "numpy", "env": "lab"}
    assert infer("ollama pull qwen3.5:9b") == {"kind": "ollama_model", "name": "qwen3.5:9b"}
    assert infer("sudo systemctl enable --now docker") == {"kind": "service", "name": "docker"}
    assert infer("systemctl --user start syncthing") == {"kind": "service", "name": "syncthing", "user": True}
    assert infer("cargo install ripgrep") == {"kind": "program", "name": "ripgrep"}
    assert infer("go install golang.org/x/tools/gopls@latest") == {"kind": "program", "name": "gopls"}
    assert infer("mkdir -p ~/models/kiwix") == {"kind": "path", "path": "~/models/kiwix"}
    assert infer("echo 'vm.swappiness=10' | sudo tee -a /etc/sysctl.d/99-carlegid.conf") == {
        "kind": "file_contains", "path": "/etc/sysctl.d/99-carlegid.conf", "text": "vm.swappiness=10"}
    assert infer("sudo sysctl -w vm.swappiness=10") == {"kind": "sysctl", "key": "vm.swappiness", "value": "10"}
    # what cannot be told stays without a check
    for command in ("pip install -r requirements.txt", "pip install .", "systemctl restart nginx", "mkdir build",
                    "echo hello >> notes.txt", "git clone https://x/y.git", "sudo apt install ffmpeg && ollama pull m"):
        check = infer(command)
        assert check is None or check["kind"] == "program", command      # apt keeps its own (first) check
    assert first_package(["--index-url", "https://x", "torch==2.4"]) == "torch"


def test_python_package_in_a_conda_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CONDA_EXE", raising=False)
    env = tmp_path / "miniforge3" / "envs" / "tools"
    site = env / "lib" / "python3.12" / "site-packages"
    site.mkdir(parents=True)
    check = {"kind": "python_package", "name": "PyReadStat", "env": "tools"}
    assert probes.probe(check) is False
    (site / "pyreadstat-1.2.8.dist-info").mkdir()
    assert probes.probe(check) == (probes.PACKAGE_IN_ENV, {"package": "PyReadStat", "env": "tools"})
    (env / "conda-meta").mkdir()
    (env / "conda-meta" / "lilypond-2.24.4-h1234_0.json").write_text("{}", encoding="utf-8")
    assert probes.probe({"kind": "python_package", "name": "lilypond", "env": "tools"})
    (env / "bin").mkdir()
    assert probes.probe({"kind": "python_package", "name": "lilypond", "env": str(env / "bin" / "python")})
    assert probes.probe({"kind": "python_package", "name": "x", "env": "missing"}) is False


def test_file_contains_sysctl_and_setting(tmp_path, monkeypatch):
    target = tmp_path / "99.conf"
    check = {"kind": "file_contains", "path": str(target), "text": "vm.swappiness=10"}
    assert probes.probe(check) is False
    target.write_text("# tuning\nvm.swappiness=10\n", encoding="utf-8")
    assert probes.probe(check) == (probes.FILE_CONTAINS, {"path": str(target)})
    proc = tmp_path / "proc_sys"
    (proc / "vm").mkdir(parents=True)
    (proc / "vm" / "swappiness").write_text("60\n", encoding="utf-8")
    monkeypatch.setattr(probes, "PROC_SYS", proc)
    sysctl = {"kind": "sysctl", "key": "vm.swappiness", "value": "10"}
    assert probes.probe(sysctl) is False
    (proc / "vm" / "swappiness").write_text("10\n", encoding="utf-8")
    assert probes.probe(sysctl) == (probes.VALUE_SET, {"key": "vm.swappiness", "value": "10"})
    assert probes.probe({"kind": "sysctl", "key": "../etc/passwd", "value": "1"}) is None
    settings = SimpleNamespace(agent=SimpleNamespace(conventions_digest=True))
    setting = {"kind": "setting", "key": "agent.conventions_digest", "value": "true"}
    assert probes.probe(setting, settings)
    assert probes.probe({**setting, "value": False}, settings) is False
    assert probes.probe(setting, None) is None and probes.probe({**setting, "key": "agent.__class__"}, settings) is None


def test_service_and_ollama_model(tmp_path, monkeypatch):
    cgroup = tmp_path / "cgroup"
    monkeypatch.setattr(probes, "CGROUP_ROOT", cgroup)
    check = {"kind": "service", "name": "docker"}
    assert probes.probe(check) is None                                   # no cgroup v2: cannot be told
    (cgroup / "system.slice" / "docker.service").mkdir(parents=True)
    (cgroup / "cgroup.controllers").write_text("cpu memory\n", encoding="utf-8")
    (cgroup / "system.slice" / "docker.service" / "cgroup.procs").write_text("", encoding="utf-8")
    assert probes.probe(check) is False
    (cgroup / "system.slice" / "docker.service" / "cgroup.procs").write_text("1234\n", encoding="utf-8")
    assert probes.probe(check) == (probes.SERVICE_RUNNING, {"service": "docker"})

    store = tmp_path / "models"
    monkeypatch.setenv("OLLAMA_MODELS", str(store))
    monkeypatch.setattr(probes, "OLLAMA_STORES", ())
    model = {"kind": "ollama_model", "name": "qwen3.5:9b"}
    assert probes.probe(model) is False
    manifest = store / "manifests" / "registry.ollama.ai" / "library" / "qwen3.5" / "9b"
    manifest.parent.mkdir(parents=True)
    manifest.write_text("{}", encoding="utf-8")
    assert probes.probe(model) == (probes.MODEL_PULLED, {"model": "qwen3.5:9b"})
    assert probes.manifest_parts("hf.co/org/m-gguf:Q4") == ("hf.co", "org", "m-gguf", "Q4")
    assert probes.manifest_parts("user/m") == ("registry.ollama.ai", "user", "m", "latest")


def test_listing_and_turn_note_show_the_new_detectors(services, tmp_path):
    target = tmp_path / "profile"
    target.write_text("export CarlEgid=1\n", encoding="utf-8")
    store = ua.user_action_store(services)
    item, _ = store.create(None, "Add the variable", command=f"echo 'export CarlEgid=1' >> {target}")
    assert item["check"]["kind"] == "file_contains"
    shown = {i["id"]: i for i in asyncio.run(ua.with_detection(services, store.list(None)))}
    assert shown[item["id"]]["detected_done"]
    assert "now contains the expected text" in ua.turn_note(services, None, "what's left?", first_turn=False)
    hidden = asyncio.run(ua.with_detection(services, store.list(None), restricted=True))
    assert not any(i.get("detected_done") for i in hidden)
