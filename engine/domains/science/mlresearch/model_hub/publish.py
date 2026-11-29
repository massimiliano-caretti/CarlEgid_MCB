"""
FEAT-4: publish to Hugging Face what this computer made, owner only, OFF until the owner turns on and stores the
Hugging Face token (hub_token.py, UNS-D1): a LoRA adapter, an exported GGUF or a dataset, into a repository the owner
names, PRIVATE unless he chooses public.

    plan(settings, source, repo_id, kind, private)
            what would leave this computer: the files with their sizes (training leftovers never: optimizer and
            scheduler states, RNG states, trainer state, partial and temporary files, anything that looks like a key or
            a token), the README model / dataset card written when the folder has none, and for a dataset the personal
            data found in its text files (e-mail addresses, phone numbers, IBANs, tax codes: knowledge/share_check.py),
            which a PUBLIC upload must acknowledge
    Publisher.start(settings, plan, accept_warnings)
            one background upload (huggingface_hub.HfApi: create_repo exist_ok, then upload_folder / upload_file with
            the same exclusions), its state read by Publisher.get(job_id); the token is never in a state, a log or an
            error text

Only a path inside the training folder (<training_dir>: the runs, their exports, the datasets) can be published.
"""

from __future__ import annotations

import asyncio
import fnmatch
import re
import threading
import time
from pathlib import Path
from typing import Any

from engine.core.ids import new_id

KINDS = ("model", "dataset")
REPO_ID = re.compile(r"^[A-Za-z0-9][\w.-]{0,95}/[A-Za-z0-9][\w.-]{0,95}$")
EXCLUDED = ("optimizer.pt", "optimizer.bin", "scheduler.pt", "rng_state*.pth", "trainer_state.json", "training_args.bin",
            "*.partial", "*.tmp", "*.lock", ".env", "*.key", "*.pem", "*secret*", "*token*", "run.json", "plan.json",
            "*.log", "events.out.tfevents*")
EXCLUDED_DIRS = ("checkpoint-*", "logs", "metrics", "__pycache__", ".git", ".cache")
TOKENIZER_FILES = ("tokenizer.json", "tokenizer_config.json", "special_tokens_map.json", "tokenizer.model")
TEXT_SUFFIXES = (".jsonl", ".json", ".csv", ".tsv", ".txt", ".md")
SCAN_BYTES = 20 * 1024 * 1024
MAX_FILES = 2000
MAX_JOBS = 20


class PublishProblem(ValueError):
    """Why this cannot be published (shown to the owner)."""


def _excluded(relative: str) -> bool:
    parts = relative.split("/")
    if any(fnmatch.fnmatch(part, pattern) for part in parts[:-1] for pattern in EXCLUDED_DIRS):
        return True
    name = parts[-1]
    if name in TOKENIZER_FILES:                          # "token" in the name, but the model needs them
        return False
    return any(fnmatch.fnmatch(name.lower(), pattern) for pattern in EXCLUDED)


def source_files(settings: Any, source: str | Path) -> tuple[Path, list[dict[str, Any]]]:
    """(the checked source, its publishable files [{name, size}]); PublishProblem outside the training folder."""
    from engine.domains.science.mlresearch.training.run_record import training_root

    root = training_root(settings).resolve()
    path = Path(str(source or "")).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError):
        raise PublishProblem("this file or folder does not exist") from None
    if resolved != root and root not in resolved.parents:
        raise PublishProblem("only what CarlEgid trained or built (the training folder) can be published")
    if resolved.is_file():
        if _excluded(resolved.name):
            raise PublishProblem("this file is never published (a training state, a key or a temporary file)")
        return resolved, [{"name": resolved.name, "size": resolved.stat().st_size}]
    found = []
    for item in sorted(resolved.rglob("*")):
        if len(found) >= MAX_FILES:
            raise PublishProblem(f"more than {MAX_FILES} files: publish a smaller folder")
        if item.is_symlink() or not item.is_file():
            continue                                     # a link could point outside the training folder
        relative = item.relative_to(resolved).as_posix()
        if not _excluded(relative):
            found.append({"name": relative, "size": item.stat().st_size})
    if not found:
        raise PublishProblem("nothing to publish in this folder")
    return resolved, found


def _personal_data(base: Path, files: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The personal data found in a dataset's text files (at most SCAN_BYTES read), masked."""
    from engine.knowledge.share_check import scan_files

    rows, budget = [], SCAN_BYTES
    for item in files:
        if budget <= 0 or not item["name"].lower().endswith(TEXT_SUFFIXES):
            continue
        path = base / item["name"] if base.is_dir() else base
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                text = handle.read(budget)
        except OSError:
            continue
        budget -= len(text)
        rows.append((item["name"], text))
    return scan_files(rows)["files"]


def card(kind: str, repo_id: str, meta: dict[str, Any]) -> str:
    """A short model / dataset card (README.md) for a folder that has none: what it is, how it was made."""
    lines = ["---"]
    if kind == "model" and meta.get("base_model"):
        lines.append(f"base_model: {meta['base_model']}")
    if meta.get("adapter"):
        lines += ["library_name: peft", "tags:", "- lora"]
    lines += ["---", "", f"# {repo_id.split('/')[-1]}", ""]
    if kind == "model":
        made = f"Fine-tuned with CarlEgid ({meta.get('method') or 'LoRA'})"
        lines.append(made + (f" from `{meta['base_model']}`." if meta.get("base_model") else "."))
    else:
        lines.append("A dataset built with CarlEgid.")
    return "\n".join(lines) + "\n"


def plan(settings: Any, source: str | Path, repo_id: str, kind: str, private: bool = True,
         meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """What would be published (see the module docstring); PublishProblem when it cannot be."""
    from engine.domains.science.mlresearch.model_hub import hub_token

    if kind not in KINDS:
        raise PublishProblem(f"kind must be one of {', '.join(KINDS)}")
    if not REPO_ID.match(str(repo_id or "")):
        raise PublishProblem("the repository must be <user or organisation>/<name>")
    base, files = source_files(settings, source)
    has_card = any(item["name"].lower() == "readme.md" for item in files)
    warnings = _personal_data(base, files) if kind == "dataset" else []
    return {"source": str(base), "repo_id": repo_id, "kind": kind, "private": bool(private), "files": files,
            "total": sum(item["size"] for item in files), "card": "" if has_card else card(kind, repo_id, meta or {}),
            "personal_data": warnings, "token": hub_token.state(settings),
            "url": f"https://huggingface.co/{'datasets/' if kind == 'dataset' else ''}{repo_id}"}


class Publisher:
    """The uploads of this engine run (in memory): one thread each, their state polled by the page."""

    def __init__(self, api_factory=None):
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._api_factory = api_factory                 # tests: a fake HfApi

    def get(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            job = self._jobs.get(job_id)
            return dict(job) if job else None

    def _set(self, job_id: str, **values: Any) -> None:
        with self._lock:
            self._jobs[job_id].update(values)

    async def start(self, settings: Any, prepared: dict[str, Any], accept_warnings: bool = False) -> dict[str, Any]:
        from engine.domains.science.mlresearch.model_hub import hub_token

        token = hub_token.upload_token(settings)        # TokenOff when off or none stored
        if prepared["personal_data"] and not prepared["private"] and not accept_warnings:
            raise PublishProblem("the dataset contains personal data: publish it private, or confirm the public upload")
        job_id = new_id()
        with self._lock:
            finished = [key for key, job in self._jobs.items() if job["state"] in ("done", "failed")]
            for key in finished[:max(0, len(self._jobs) - MAX_JOBS + 1)]:
                del self._jobs[key]
            self._jobs[job_id] = {"id": job_id, "state": "running", "repo_id": prepared["repo_id"],
                                  "url": prepared["url"], "error": "", "started": time.time(), "seconds": 0.0,
                                  "total": prepared["total"]}
        asyncio.get_running_loop().run_in_executor(None, self._upload, job_id, prepared, token)
        return self.get(job_id)

    def _upload(self, job_id: str, prepared: dict[str, Any], token: str) -> None:
        import os

        started = time.time()
        os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
        try:
            if self._api_factory is not None:
                api = self._api_factory(token)
            else:
                from huggingface_hub import HfApi

                api = HfApi(token=token, library_name="carlegid")
            kind, repo_id, source = prepared["kind"], prepared["repo_id"], Path(prepared["source"])
            api.create_repo(repo_id, private=prepared["private"], repo_type=kind, exist_ok=True)
            message = "Published from CarlEgid"
            if source.is_dir():
                api.upload_folder(repo_id=repo_id, folder_path=str(source), repo_type=kind, commit_message=message,
                                  allow_patterns=[item["name"] for item in prepared["files"]])
            else:
                api.upload_file(path_or_fileobj=str(source), path_in_repo=source.name, repo_id=repo_id,
                                repo_type=kind, commit_message=message)
            if prepared["card"]:
                api.upload_file(path_or_fileobj=prepared["card"].encode("utf-8"), path_in_repo="README.md",
                                repo_id=repo_id, repo_type=kind, commit_message="Card written by CarlEgid")
            self._set(job_id, state="done", seconds=round(time.time() - started, 1))
        except Exception as exc:                        # the token never reaches the text
            text = str(exc).replace(token, "***")[:300] if token else str(exc)[:300]
            self._set(job_id, state="failed", error=f"{type(exc).__name__}: {text}",
                      seconds=round(time.time() - started, 1))


__all__ = ["KINDS", "PublishProblem", "Publisher", "card", "plan", "source_files"]
