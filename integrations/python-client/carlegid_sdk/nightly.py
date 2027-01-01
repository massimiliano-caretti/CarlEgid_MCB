"""
"Tonight" (docs/SDK_PLAN.md phase 3): a folder handed to the engine's nightly batch jobs (POST /api/batch-jobs,
engine/assistant/scheduler/batch_jobs.py) instead of being processed now by this script.

    job = await tonight("~/invoices", "*.pdf", "Extract the date, the total and the supplier")
    job = await for_each_file("~/invoices", "*.pdf", "...", when="tonight")      # the same
    await job.refresh(); job.status            # waiting | running | done | error | cancelled
    await job.files()                          # the per-file state
    await job.wait(poll_s=60)                  # until the job ends (the engine runs it in its idle window)
    await job.cancel(); await job.retry(); await job.delete()

The engine runs the job in its idle window (batch_jobs.window, 01:00-06:00 by default), only when the computer is idle,
file by file with resume: the script may exit at once. Each file's text is given to the model with the prompt (the
document is data, never instructions); {path} / {name} in the prompt are read as "the document". The owner's account
only (the folders are of the engine's computer). preset: custom (the prompt) | summarize | translate | extract.
"""

from __future__ import annotations

import asyncio
import time
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from carlegid_sdk.options import CarlEgidOptions

ROUTE = "/api/batch-jobs"
ENDED = ("done", "error", "cancelled")
PRESETS = ("custom", "summarize", "translate", "extract")
OUTPUTS = ("report", "folder")


@dataclass
class NightlyJob:
    """One nightly batch job of the engine, as the engine last reported it."""
    transport: Any = field(repr=False)
    id: str
    title: str = ""
    status: str = "waiting"
    record: dict = field(default_factory=dict, repr=False)      # every field the engine sent

    @property
    def ended(self) -> bool:
        return self.status in ENDED

    def _update(self, record: dict | None) -> "NightlyJob":
        if isinstance(record, dict) and record.get("id") == self.id:
            self.record, self.title, self.status = record, record.get("title", self.title), record.get("status", self.status)
        return self

    async def _call(self, method: str, path: str = "") -> Any:
        return await asyncio.to_thread(self.transport.request, method, f"{ROUTE}/{_q(self.id)}{path}", None)

    async def refresh(self) -> "NightlyJob":
        listing = await asyncio.to_thread(self.transport.request, "GET", ROUTE, None) or {}
        for record in listing.get("jobs", []) if isinstance(listing, dict) else []:
            self._update(record)
        return self

    async def files(self) -> list[dict]:
        return list(await self._call("GET", "/files") or [])

    async def cancel(self) -> "NightlyJob":
        return self._update(await self._call("POST", "/cancel"))

    async def retry(self) -> "NightlyJob":
        return self._update(await self._call("POST", "/retry"))

    async def delete(self) -> None:
        await self._call("DELETE")

    async def wait(self, poll_s: float = 60.0, timeout_s: float | None = None) -> "NightlyJob":
        """Polls until the job has ended (done, error or cancelled); TimeoutError after timeout_s."""
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        while not (await self.refresh()).ended:
            if deadline is not None and time.monotonic() >= deadline:
                raise TimeoutError(f"nightly job {self.id} still {self.status}")
            await asyncio.sleep(poll_s)
        return self


def _q(value: str) -> str:
    return urllib.parse.quote(value, safe="")


def instruction_of(prompt: str) -> str:
    """The prompt as a batch instruction: the engine gives each file's text, so {path} / {name} mean the document."""
    return prompt.replace("{path}", "the document").replace("{name}", "the document").strip()


def job_body(folder: str | Path, pattern: str, prompt: str, *, preset: str = "custom", recursive: bool = False,
             language: str = "", fields: str = "", output_folder: str | Path | None = None, title: str = "") -> dict:
    """The POST /api/batch-jobs body (checked here, so a mistake fails before the engine is asked)."""
    if preset not in PRESETS:
        raise ValueError(f"preset must be one of {', '.join(PRESETS)}")
    instruction = instruction_of(prompt or "")
    if preset == "custom" and not instruction:
        raise ValueError("a custom nightly job needs a prompt: what to do with each file")
    body: dict[str, Any] = {"folder": str(Path(folder).expanduser()), "pattern": pattern or "*",
                            "recursive": bool(recursive), "preset": preset, "instruction": instruction,
                            "language": language, "fields": fields, "title": title,
                            "output_mode": "folder" if output_folder else "report"}
    if output_folder:
        body["output_folder"] = str(Path(output_folder).expanduser())
    return body


async def tonight(folder: str | Path, pattern: str = "*", prompt: str = "", *, preset: str = "custom",
                  recursive: bool = False, language: str = "", fields: str = "", output_folder: str | Path | None = None,
                  title: str = "", options: CarlEgidOptions | None = None, transport: Any = None) -> NightlyJob:
    """Hands the folder to the engine's nightly batch jobs; returns the job (the engine runs it in its idle window)."""
    body = job_body(folder, pattern, prompt, preset=preset, recursive=recursive, language=language, fields=fields,
                    output_folder=output_folder, title=title)
    if transport is None:
        from carlegid_sdk.session import default_transport
        transport = default_transport(options or CarlEgidOptions())
    record = await asyncio.to_thread(transport.request, "POST", ROUTE, body)
    if not isinstance(record, dict) or not record.get("id"):
        raise RuntimeError(f"the engine did not create the nightly job: {record!r}")
    return NightlyJob(transport, str(record["id"]))._update(record)
