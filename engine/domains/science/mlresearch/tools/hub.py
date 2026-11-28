"""The MlHubTool tool."""

from __future__ import annotations

import shutil
from typing import Any


from engine.domains.framework.spec import OnlineService
from engine.core.i18n import msg
from engine.storage.output_names import free_sibling
from engine.tools.framework.base import ToolContext, ToolResult
from engine.domains.framework.domain_tool import DomainTool
from engine.tools.framework.definition import ToolAnnotations

from engine.domains.science.mlresearch.tools import specs
from engine.domains.science.mlresearch.tools.common import HF_DOWNLOAD, _outputs, _path, _result


PICKLE_SUFFIXES = (".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle", ".joblib", ".npy")

HF_INFO = OnlineService("huggingface_info", "Hugging Face Hub (model / dataset information)",
                        "model and dataset cards, licences, file lists and sizes", consent=False,
                        note="public metadata; the repository name is sent")


# --------------------------------------------------------------------------- #
# ml_hub
# --------------------------------------------------------------------------- #

HUB = "https://huggingface.co"


def _client():
    import httpx

    return httpx.AsyncClient(timeout=60, follow_redirects=True, headers={"User-Agent": "CarlEgid"})


def _repo(raw: Any) -> str:
    import re

    text = str(raw or "").strip().removeprefix(HUB + "/").strip("/")
    if not re.fullmatch(r"[\w.-]+(/[\w.-]+)?", text):
        raise ValueError(f"not a Hugging Face repository id: {raw!r}")
    return text


class MlHubTool(DomainTool):
    name = "ml_hub"
    group = "science"
    read_only = False
    path_scope = "file_write"
    path_arguments = ("destination",)
    description = (
        "Hugging Face Hub over the network (huggingface.co; the repository id is sent): info returns a model's or "
        "dataset's public metadata (licence and its class, gated flag, files and sizes, tags, downloads, commit "
        "sha); download fetches the named files into a folder. download needs the user's online consent for "
        "Hugging Face downloads and a confirmation of every call; pickle checkpoints (.bin .pt .pth .ckpt .pkl "
        ".pickle .joblib .npy) are refused (use .safetensors); a free disk space check comes first; files are "
        "written as NEW files (an existing name gets a free sibling name); gated files need the licence accepted on "
        "the Hub. Show the user the licence (info) before proposing a download. Local model files: ml_inspect.")
    operation_key = "action"
    operations = specs.HUB_SPECS
    input_schema = {"type": "object", "properties": {
        "action": {"type": "string", "enum": list(operations), "description": "info: metadata; download: files"},
        "repo": {"type": "string", "description": "Repository id 'owner/name' or 'name' (or its https://huggingface.co/ URL)"},
        "kind": {"type": "string", "enum": ["model", "dataset"], "default": "model",
                 "description": "Repository kind"},
        "files": {"type": "array", "items": {"type": "string"},
                  "description": "download: exact file names as info lists them (subfolder paths included)"},
        "destination": {"type": "string",
                        "description": "download: target folder (absent: outputs/<owner>__<name> of the chat)"},
        "revision": {"type": "string",
                     "description": "download: branch, tag or commit (absent: the commit info reports, else main)"}},
        "required": ["action", "repo"]}
    annotations = ToolAnnotations(destructive_hint=False, open_world_hint=True)

    def requires_confirmation(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "download"

    def always_confirm(self, arguments: dict, context: ToolContext) -> bool:
        return arguments.get("action") == "download"

    def permission_summary(self, arguments: dict) -> str:
        if arguments.get("action") == "download":
            return msg("Download from Hugging Face {repo}: {files}\ninto {destination}",
                       repo=str(arguments.get("repo") or ""),
                       files=", ".join(str(f) for f in arguments.get("files") or []),
                       destination=str(arguments.get("destination") or "outputs"))
        return msg("Hugging Face information: {repo}", repo=str(arguments.get("repo") or ""))

    async def _info(self, repo: str, kind: str) -> dict:
        prefix = "datasets/" if kind == "dataset" else "models/"
        async with _client() as client:
            response = await client.get(f"{HUB}/api/{prefix}{repo}", params={"blobs": "true"})
        if response.status_code == 404:
            raise ValueError(f"{repo}: not found on the Hub (or private)")
        if response.status_code >= 400:
            raise ValueError(f"the Hub answered HTTP {response.status_code}")
        data = response.json()
        card = data.get("cardData") or {}
        licence = card.get("license") or next((t.split(":", 1)[1] for t in data.get("tags") or []
                                               if t.startswith("license:")), None)
        files = [{"name": s.get("rfilename"), "size_mb": round((s.get("size") or 0) / 2**20, 1)}
                 for s in data.get("siblings") or []]
        return {"repo": repo, "kind": kind, "licence": licence, "gated": data.get("gated"),
                "downloads": data.get("downloads"), "pipeline": data.get("pipeline_tag"),
                "library": data.get("library_name"), "tags": (data.get("tags") or [])[:30], "files": files[:300],
                "total_size_mb": round(sum(f["size_mb"] for f in files), 1), "sha": data.get("sha")}

    async def run(self, arguments: dict, context: ToolContext) -> ToolResult:
        from engine.domains.framework import online
        from engine.domains.science.mlresearch.licences import classify

        action = str(arguments.get("action") or "")
        kind = "dataset" if arguments.get("kind") == "dataset" else "model"
        try:
            repo = _repo(arguments.get("repo"))
        except ValueError as exc:
            return ToolResult.failure(str(exc))
        if action not in ("info", "download"):
            return ToolResult.failure("action: info or download")
        if action == "download":
            files = [str(f) for f in arguments.get("files") or []]
            if not files:
                return ToolResult.failure("name the files to download (ml_hub info lists them)")
            pickles = [f for f in files if f.lower().endswith(PICKLE_SUFFIXES)]
            if pickles:
                return ToolResult.failure(f"refused: {', '.join(pickles)} are pickle checkpoints (they run code when "
                                          "loaded); download the .safetensors files instead")
            refusal = await online.ensure_online(context, HF_DOWNLOAD, f"download {repo}: {', '.join(files)[:200]}")
            if refusal:
                return ToolResult.failure(refusal)
        else:
            refusal = await online.ensure_online(context, HF_INFO, f"information on {repo}")
            if refusal:
                return ToolResult.failure(refusal)
        try:
            info = await self._info(repo, kind)
        except Exception as exc:                                      # network errors become a clear message
            return ToolResult.failure(f"Hugging Face Hub not reached: {exc}")
        info["licence_check"] = classify(str(info.get("licence") or ""))
        if action == "info":
            return _result(f"ml_hub info {repo}", info)
        return await self._download(repo, kind, files, arguments, info, context)

    async def _download(self, repo: str, kind: str, files: list[str], arguments: dict, info: dict,
                        context: ToolContext) -> ToolResult:
        sizes = {f["name"]: f["size_mb"] for f in info["files"]}
        unknown = [f for f in files if f not in sizes]
        if unknown:
            return ToolResult.failure(f"not in {repo}: {', '.join(unknown)}")
        destination = _path(arguments.get("destination"), context) or _outputs(context) / repo.replace("/", "__")
        destination.mkdir(parents=True, exist_ok=True)
        needed = sum(sizes[f] for f in files) * 2**20
        if shutil.disk_usage(destination).free < needed * 1.1:
            return ToolResult.failure(f"not enough disk space in {destination}: {needed / 2**30:.1f} GB needed")
        revision = str(arguments.get("revision") or info.get("sha") or "main")
        prefix = "datasets/" if kind == "dataset" else ""
        written = []
        async with _client() as client:
            for name in files:
                target = free_sibling(destination / name)                 # never replaces a file
                target.parent.mkdir(parents=True, exist_ok=True)
                await context.status(msg("Downloading {name}", name=name))
                async with client.stream("GET", f"{HUB}/{prefix}{repo}/resolve/{revision}/{name}") as response:
                    if response.status_code >= 400:
                        return ToolResult.failure(f"{name}: HTTP {response.status_code}" +
                                                  (" (gated: accept the licence on the Hub first)"
                                                   if response.status_code in (401, 403) else ""))
                    with target.open("xb") as handle:
                        async for chunk in response.aiter_bytes(1 << 20):
                            handle.write(chunk)
                written.append(target)
        return _result(f"ml_hub download {repo}", {"revision": revision, "licence": info.get("licence"),
                                                   "licence_check": info["licence_check"]}, written)
