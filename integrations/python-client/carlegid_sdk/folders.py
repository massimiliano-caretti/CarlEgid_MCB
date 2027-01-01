"""
Repetitive work on a folder (docs/SDK_PLAN.md phase 3): for_each_file(folder, pattern, prompt) -> FolderReport.

Each matching file gets its own turn in a new chat, one after the other (the engine's model queue decides when each
runs). The prompt names the file with {path} / {name} (or the path is appended). Resume: with `state_file` every
finished file is written down at once with its size and modification time; a run started again skips the files
already done and unchanged. The report lists done, skipped and failed files with each result.
when="tonight" hands the folder to the engine's nightly batch jobs instead (carlegid_sdk/nightly.py): the call returns
the NightlyJob at once and the engine processes the files in its idle window.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from carlegid_sdk.options import CarlEgidOptions


@dataclass
class FolderReport:
    done: dict[str, Any] = field(default_factory=dict)      # relative path -> ResultMessage
    skipped: list[str] = field(default_factory=list)        # already done in an earlier run
    failed: dict[str, str] = field(default_factory=dict)    # relative path -> error

    def summary(self) -> str:
        return f"{len(self.done)} done, {len(self.skipped)} skipped, {len(self.failed)} failed"


def _mark(path: Path) -> list:
    status = path.stat()
    return [status.st_size, int(status.st_mtime)]


def _load(state_file: Path | None) -> dict:
    if state_file is None:
        return {}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(state_file: Path, state: dict) -> None:
    temporary = state_file.with_suffix(state_file.suffix + ".tmp")
    temporary.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    os.replace(temporary, state_file)


def prompt_for(prompt: str, path: Path) -> str:
    if "{path}" in prompt or "{name}" in prompt:
        return prompt.replace("{path}", str(path)).replace("{name}", path.name)
    return f"{prompt}\n\nFile: {path}"


async def for_each_file(folder: str | Path, pattern: str, prompt: str, options: CarlEgidOptions | None = None,
                        state_file: str | Path | None = None, transport: Any = None, when: str = "now",
                        **nightly: Any) -> Any:
    """FolderReport now; when="tonight": the engine's NightlyJob (nightly: preset, recursive, output_folder, title...)."""
    from carlegid_sdk.session import CarlEgidClient

    if when == "tonight":
        from carlegid_sdk.nightly import tonight
        return await tonight(folder, pattern, prompt, options=options, transport=transport, **nightly)
    if when != "now":
        raise ValueError("when must be 'now' or 'tonight'")

    root = Path(folder).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"not a folder: {folder}")
    state_path = Path(state_file).expanduser() if state_file else None
    state, report = _load(state_path), FolderReport()
    base = options or CarlEgidOptions()
    for path in sorted(p for p in root.glob(pattern) if p.is_file()):
        relative = str(path.relative_to(root))
        if state.get(relative) == _mark(path):
            report.skipped.append(relative)
            continue
        client = CarlEgidClient(base.copy(resume=None, continue_conversation=False), transport)
        try:
            async with client:
                result = await client.ask(prompt_for(prompt, path))
        except Exception as exc:                              # one file's failure never stops the others
            report.failed[relative] = str(exc)
            continue
        transport = transport or client.transport             # one connection for the whole folder
        if result is None or result.is_error:
            report.failed[relative] = getattr(result, "error", "") or "no answer"
            continue
        report.done[relative] = result
        if state_path is not None:
            state[relative] = _mark(path)
            _save(state_path, state)
    return report
