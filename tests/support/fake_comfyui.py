"""
A fake ComfyUI HTTP server for the tests (no GPU, no model): the routes CarlEgid's client uses, with ComfyUI's own
rules for its folders (output/, input/, temp/ under its base directory; a filename_prefix's folders stay inside
output/; an upload's subfolder inside input/). Each queued prompt "runs" at once: every node with a filename_prefix
writes one file (<prefix>_00001_.<ext>) and every run also leaves a preview in temp/, as a PreviewImage node would.

    with FakeComfyUI(tmp_path) as comfy:   comfy.url, comfy.base, comfy.prompts (the workflows received),
                                           comfy.uploads (the forms received), comfy.history, comfy.files()
"""

from __future__ import annotations

import asyncio
import os
import socket
import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse

from tests.support.samples.media_bytes import media_bytes

EXTENSIONS = {"SaveImage": "png", "SaveAudioMP3": "mp3", "SaveAnimatedWEBP": "webp", "SaveWEBM": "webm"}


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class FakeComfyUI:
    def __init__(self, base: Path) -> None:
        self.base = Path(base)
        for name in ("output", "input", "temp"):
            (self.base / name).mkdir(parents=True, exist_ok=True)
        self.port = _free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.prompts: list[dict] = []
        self.uploads: list[dict] = []
        self.history: dict[str, dict] = {}
        self.deleted: list[str] = []
        self._server = None
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------------ the folders
    def files(self) -> set[str]:
        """Every file and folder under output/, input/ and temp/ (relative to the base)."""
        found = set()
        for name in ("output", "input", "temp"):
            for folder, children, files in os.walk(self.base / name):
                for item in (*children, *files):
                    found.add(str((Path(folder) / item).relative_to(self.base)))
        return found

    def _inside(self, kind: str, *parts: str) -> Path:
        root = (self.base / kind).resolve()
        path = (root / Path(*[p for p in parts if p])).resolve()
        if os.path.commonpath((root, path)) != str(root):
            raise ValueError("outside ComfyUI's folder")
        return path

    def _save(self, prefix: str, extension: str) -> dict:
        subfolder, name = os.path.dirname(os.path.normpath(prefix)), os.path.basename(os.path.normpath(prefix))
        folder = self._inside("output", subfolder)
        folder.mkdir(parents=True, exist_ok=True)
        counter = 1 + len(list(folder.glob(f"{name}_*_.{extension}")))
        filename = f"{name}_{counter:05d}_.{extension}"
        (folder / filename).write_bytes(media_bytes(extension))
        return {"filename": filename, "subfolder": subfolder, "type": "output"}

    def _run(self, workflow: dict) -> dict:
        outputs: dict[str, dict] = {}
        for node_id, node in workflow.items():
            inputs = node.get("inputs") or {}
            if node.get("class_type") in ("LoadImage", "LoadImageMask"):
                if not self._inside("input", str(inputs.get("image"))).is_file():
                    raise ValueError(f"image not uploaded: {inputs.get('image')}")
            prefix = inputs.get("filename_prefix")
            if isinstance(prefix, str):
                key = "audio" if node["class_type"] == "SaveAudioMP3" else "images"
                outputs[node_id] = {key: [self._save(prefix, EXTENSIONS.get(node["class_type"], "png"))]}
        preview = f"ComfyUI_temp_{uuid.uuid4().hex[:5]}_00001_.png"            # a PreviewImage of the run
        (self.base / "temp" / preview).write_bytes(media_bytes("png"))
        outputs["preview"] = {"images": [{"filename": preview, "subfolder": "", "type": "temp"}]}
        return outputs

    # ------------------------------------------------------------------ the server
    def _app(self) -> FastAPI:
        app = FastAPI()

        @app.get("/system_stats")
        async def stats():
            return {"system": {"argv": ["main.py", "--base-directory", str(self.base)]}}

        @app.post("/upload/image")
        async def upload(request: Request):
            form = await request.form()
            image = form["image"]
            subfolder = str(form.get("subfolder") or "")
            self.uploads.append({key: str(value) for key, value in form.items() if key != "image"})
            folder = self._inside("input", subfolder)
            folder.mkdir(parents=True, exist_ok=True)
            (folder / image.filename).write_bytes(await image.read())
            return {"name": image.filename, "subfolder": subfolder, "type": "input"}

        @app.post("/prompt")
        async def prompt(request: Request):
            body = await request.json()
            self.prompts.append(body["prompt"])
            prompt_id = uuid.uuid4().hex
            try:
                outputs = self._run(body["prompt"])
            except ValueError as exc:
                return JSONResponse({"error": {"message": str(exc)}}, status_code=400)
            self.history[prompt_id] = {"status": {"completed": True, "status_str": "success"}, "outputs": outputs,
                                       "prompt": body["prompt"]}
            return {"prompt_id": prompt_id}

        @app.get("/history/{prompt_id}")
        async def one(prompt_id: str):
            return {prompt_id: self.history[prompt_id]} if prompt_id in self.history else {}

        @app.post("/history")
        async def forget(request: Request):
            for prompt_id in (await request.json()).get("delete", []):
                self.history.pop(prompt_id, None)
                self.deleted.append(prompt_id)
            return {}

        @app.post("/queue")
        async def queue(request: Request):
            return {}

        @app.post("/free")
        async def free(request: Request):
            return {}

        @app.get("/view")
        async def view(filename: str, subfolder: str = "", type: str = "output"):
            return FileResponse(self._inside(type, subfolder, filename))

        return app

    def __enter__(self) -> "FakeComfyUI":
        import uvicorn

        config = uvicorn.Config(self._app(), host="127.0.0.1", port=self.port, log_level="warning", lifespan="off")
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=lambda: asyncio.run(self._server.serve()), daemon=True)
        self._thread.start()
        deadline = time.monotonic() + 10
        while not self._server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        return self

    def __exit__(self, *_exc) -> None:
        if self._server is not None:
            self._server.should_exit = True
        if self._thread is not None:
            self._thread.join(timeout=10)
