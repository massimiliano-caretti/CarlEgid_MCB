"""
ComfyUI as a process of the photo preset measurement's own (scripts/bench/photo_preset_bench.py): started on a free
local port with its own output / input / temp / user folders (nothing written into ComfyUI's folders, the shared
models only read), its API (prompt, history, upload, interrupt, object_info) and what a prompt's history says (the
time, the error, the picture).
"""

from __future__ import annotations

import json
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class Comfy:
    def __init__(self, root: Path, python: Path, work: Path) -> None:
        self.root, self.python, self.work = root, python, work
        self.port = free_port()
        self.base = f"http://127.0.0.1:{self.port}"
        self.log = work / "comfyui.log"
        self.process: subprocess.Popen | None = None
        self.client = uuid.uuid4().hex

    def folder(self, name: str) -> Path:
        path = self.work / name
        path.mkdir(parents=True, exist_ok=True)
        return path

    def start(self, timeout_s: int = 240, cpu: bool = False) -> None:
        command = [str(self.python), "main.py", "--listen", "127.0.0.1", "--port", str(self.port),
                   "--disable-auto-launch", "--output-directory", str(self.folder("output")),
                   "--input-directory", str(self.folder("input")), "--temp-directory", str(self.folder("temp")),
                   "--user-directory", str(self.folder("user")), *(["--cpu"] if cpu else [])]
        with self.log.open("ab") as handle:
            self.process = subprocess.Popen(command, cwd=self.root, stdout=handle, stderr=subprocess.STDOUT,
                                            start_new_session=True)
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"ComfyUI exited at start-up: see {self.log}")
            try:
                self.get("/system_stats")
                return
            except OSError:
                time.sleep(2)
        raise RuntimeError(f"ComfyUI did not answer within {timeout_s} s: see {self.log}")

    def stop(self) -> None:
        if self.process and self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=10)

    def get(self, path: str) -> dict:
        with urllib.request.urlopen(self.base + path, timeout=30) as response:
            return json.loads(response.read().decode())

    def post(self, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body or {}).encode()
        request = urllib.request.Request(self.base + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode()
        except urllib.error.HTTPError as exc:                    # a graph ComfyUI refuses: its node errors
            raise RuntimeError(f"ComfyUI {exc.code}: {exc.read().decode(errors='replace')[:800]}") from exc
        return json.loads(text) if text.strip() else {}

    def upload(self, path: Path, name: str) -> None:
        boundary = uuid.uuid4().hex
        body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"image\"; filename=\"{name}\"\r\n"
                f"Content-Type: image/png\r\n\r\n").encode() + path.read_bytes() + (
                f"\r\n--{boundary}\r\nContent-Disposition: form-data; name=\"overwrite\"\r\n\r\ntrue\r\n"
                f"--{boundary}--\r\n").encode()
        request = urllib.request.Request(self.base + "/upload/image", data=body,
                                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
        with urllib.request.urlopen(request, timeout=60):
            pass

    def log_size(self) -> int:
        return self.log.stat().st_size if self.log.exists() else 0

    def log_since(self, offset: int) -> str:
        with self.log.open("rb") as handle:
            handle.seek(offset)
            return handle.read().decode(errors="replace")

    def run(self, workflow: dict, timeout_s: int) -> dict:
        """The prompt's history entry once it ends (success or error)."""
        prompt_id = self.post("/prompt", {"prompt": workflow, "client_id": self.client})["prompt_id"]
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            history = self.get(f"/history/{prompt_id}").get(prompt_id)
            if history and history.get("status", {}).get("completed") is not None and (
                    history["status"].get("status_str") in ("success", "error")):
                return history
            time.sleep(1)
        self.post("/interrupt")
        raise TimeoutError(f"image not done within {timeout_s} s")


def history_seconds(history: dict) -> float | None:
    stamps = {name: data.get("timestamp") for name, data in history.get("status", {}).get("messages", [])}
    start = stamps.get("execution_start")
    end = stamps.get("execution_success") or stamps.get("execution_error") or stamps.get("execution_interrupted")
    return round((end - start) / 1000, 1) if start and end else None


def history_error(history: dict) -> str:
    for name, data in history.get("status", {}).get("messages", []):
        if name in ("execution_error", "execution_interrupted"):
            return f"{data.get('exception_type', name)}: {data.get('exception_message', '')}".strip()
    return ""


def graph_problems(workflow: dict, object_info: dict) -> list[str]:
    """What ComfyUI would refuse in a graph, from its /object_info: unknown nodes, files it cannot list."""
    problems = []
    for node_id, node in workflow.items():
        info = object_info.get(node["class_type"])
        if info is None:
            problems.append(f"node {node_id}: {node['class_type']} unknown")
            continue
        required = info.get("input", {}).get("required", {})
        for name, value in node["inputs"].items():
            spec = required.get(name)
            choices = spec[0] if isinstance(spec, list) and spec and isinstance(spec[0], list) else None
            if choices is not None and not isinstance(value, list) and value not in choices and value != "":
                if node["class_type"] != "LoadImage":            # the reference is uploaded at run time
                    problems.append(f"node {node_id}: {node['class_type']}.{name} = {value!r} not offered")
    return problems


def output_file(history: dict, comfy: Comfy) -> Path | None:
    for node in history.get("outputs", {}).values():
        for image in node.get("images", []):
            return comfy.work / "output" / image.get("subfolder", "") / image["filename"]
    return None
