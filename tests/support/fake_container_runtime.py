"""
A fake `podman` (or `docker`) program on PATH for the session container tests (tests/unit/sandbox/session/).

It records every command line (one JSON list per line in its log) and answers like the real program for what
CarlEgid's session container uses: `image inspect` (only the images it was given: nothing is ever pulled), `run -d`
(remembers the container, its labels and image; "already in use" for a name that runs; the image must be present,
as with --pull never), `run --rm` (runs its one /bin/sh -c command here, in its -w folder: the networked setup), `exec` (runs the command on this computer in the given folder with the given variables, in a
process tree of its own: killing the client does not stop it, as with a real container), `ps -a --filter label=...`,
`rm -f`, `info`. Any other verb (pull, build...) fails: the tests check none is ever called.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

SCRIPT = r'''#!{python}
import json, os, subprocess, sys
from pathlib import Path

LOG, STATE = Path(os.environ["FAKE_RUNTIME_LOG"]), Path(os.environ["FAKE_RUNTIME_STATE"])
argv = sys.argv[1:]
with LOG.open("a", encoding="utf-8") as log:
    log.write(json.dumps([Path(sys.argv[0]).name, *argv]) + "\n")
state = json.loads(STATE.read_text(encoding="utf-8"))


def save():
    STATE.write_text(json.dumps(state), encoding="utf-8")


def fail(text, code=125):
    sys.stderr.write(text + "\n")
    sys.exit(code)


verb = argv[0] if argv else ""
if verb == "image" and argv[1:2] == ["inspect"]:
    image = argv[-1]
    if image not in state["images"]:
        fail(f"Error: {image}: image not known")
    form = argv[argv.index("--format") + 1] if "--format" in argv else ""
    print(json.dumps(["PATH=/usr/local/bin:/usr/bin:/bin", "LANG=C.UTF-8"]) if "Env" in form else "sha256:" + "ab" * 32)
elif verb == "run":
    options = argv[1:]
    name = options[options.index("--name") + 1]
    image = options[options.index("--entrypoint") + 2]
    if state.get("fail_run"):
        fail(state["fail_run"])
    if "--rm" in options:                    # one command in a short container (the networked setup), then gone
        if image not in state["images"]:
            fail(f"Error: {image}: image not known")
        command = options[options.index("--entrypoint") + 3:]
        if state.get("fail_setup") and state["fail_setup"] in command[-1]:
            fail("setup refused by the fake", 3)
        env = dict(options[i + 1].split("=", 1) for i, part in enumerate(options[:-1]) if part == "-e")
        done = subprocess.run(["/bin/sh", *command], cwd=options[options.index("-w") + 1],
                              env={**os.environ, **env, "PATH": os.environ.get("PATH", "")})
        sys.exit(done.returncode)
    if name in state["containers"]:
        fail(f'Error: creating container storage: the container name "{name}" is already in use by 0123')
    if image not in state["images"]:
        fail(f"Error: {image}: image not known")
    labels = dict(options[i + 1].split("=", 1) for i, part in enumerate(options[:-1]) if part == "--label")
    state["containers"][name] = {"labels": labels, "image": image}
    save()
    print("c0ffee" + name)
elif verb == "exec":
    index, cwd, env = 1, None, {}
    while argv[index].startswith("-"):
        if argv[index] == "-w":
            cwd, index = argv[index + 1], index + 2
        elif argv[index] == "-e":
            key, value = argv[index + 1].split("=", 1)
            env[key], index = value, index + 2
        else:
            index += 1
    name, command = argv[index], argv[index + 1:]
    if name not in state["containers"]:
        fail(f'Error: no container with name or ID "{name}" found: no such container')
    if state.get("fail_setup") and command[:2] == ["/bin/sh", "-c"] and state["fail_setup"] in command[2]:
        fail("setup refused by the fake", 3)
    done = subprocess.run(command, cwd=cwd, env={**os.environ, **env}, start_new_session=True)
    sys.exit(done.returncode)
elif verb == "ps":
    key, value = argv[argv.index("--filter") + 1].split("=", 1)[1].split("=", 1)
    for name, container in state["containers"].items():
        if container["labels"].get(key) == value:
            print(name)
elif verb == "rm":
    for name in argv[1:]:
        if not name.startswith("-"):
            state["containers"].pop(name, None)
    save()
elif verb == "info":
    print("true")
else:
    fail(f"fake runtime: `{verb}` is never used by the session container", 2)
'''


class FakeRuntime:
    def __init__(self, folder: Path, name: str = "podman", images: tuple[str, ...] = ()):
        folder.mkdir(parents=True, exist_ok=True)
        self.folder, self.name = folder, name
        self.program = folder / name
        self.log, self.state_file = folder / "calls.jsonl", folder / "state.json"
        self.program.write_text(SCRIPT.replace("{python}", sys.executable), encoding="utf-8")
        self.program.chmod(self.program.stat().st_mode | stat.S_IXUSR)
        self.log.write_text("", encoding="utf-8")
        self.write({"images": list(images), "containers": {}})

    # ------------------------------------------------------------------ state
    def state(self) -> dict:
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def write(self, state: dict) -> None:
        self.state_file.write_text(json.dumps(state), encoding="utf-8")

    def change(self, **values) -> None:
        self.write({**self.state(), **values})

    def add_container(self, name: str, **labels: str) -> None:
        state = self.state()
        state["containers"][name] = {"labels": labels, "image": "x"}
        self.write(state)

    def running(self) -> list[str]:
        return sorted(self.state()["containers"])

    # ------------------------------------------------------------------ calls
    def calls(self, verb: str | None = None) -> list[list[str]]:
        rows = [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line.strip()]
        return [row[1:] for row in rows if verb is None or row[1:2] == [verb]]

    def reset_log(self) -> None:
        self.log.write_text("", encoding="utf-8")


def install(tmp_path: Path, monkeypatch, name: str = "podman", images: tuple[str, ...] = ()) -> FakeRuntime:
    """The fake first on PATH (and the detection caches emptied, so CarlEgid finds it)."""
    from engine.sandbox.core import detection

    fake = FakeRuntime(tmp_path / "fake-bin", name, images)
    monkeypatch.setenv("PATH", f"{fake.folder}{os.pathsep}{os.environ.get('PATH', '')}")
    monkeypatch.setenv("FAKE_RUNTIME_LOG", str(fake.log))
    monkeypatch.setenv("FAKE_RUNTIME_STATE", str(fake.state_file))
    monkeypatch.setattr(detection, "_probe_cache", {})
    return fake


__all__ = ["FakeRuntime", "install"]
