"""
The model file scan and the owner's approvals of a model's own code (UNS-23).

  pickle_scan.py   a static read of pickle opcodes (pickletools): the globals a load would import, judged
  file_scan.py     a file or folder judged by its bytes: safetensors / GGUF safe, pickle formats flagged and scanned,
                   Keras Lambda layers, program files, the auto_map custom code of the configuration
  remote_code.py   trust_remote_code approvals of an exact repository + commit, stored and revocable
  gate             before_load(folder, root): what a loader must know before it opens a model folder: the refusal
                   (a dangerous pickle) and whether its own code may run (an active approval of its source)
  remote_code_trusted(folder, root)   the same answer about its own code without the file scan: the re-check of a
                   training run's resume and of an export's merge (an approval revoked meanwhile turns it off)
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


def before_load(folder: str | Path, approvals_root: str | Path | None) -> dict[str, Any]:
    """{"refusal": "" or why it must not load, "trust_remote_code": bool, "scan": the folder scan}."""
    from engine.security.model_scan import file_scan, remote_code

    scan = file_scan.scan_folder(folder)
    refusal = ""
    if scan["dangerous"]:
        names = sorted({name for row in scan["files"] for name in file_scan.dangerous_globals(row)})
        refusal = (f"{', '.join(scan['dangerous'][:5])} would run code when loaded (a pickle importing "
                   f"{', '.join(names[:5])}): not loaded. Use the .safetensors weights")
    source = remote_code.source_of(folder)
    trusted = bool(scan["custom_code"]["needed"] and _approved(source, approvals_root))
    return {"refusal": refusal, "trust_remote_code": trusted, "source": source, "scan": scan}


def _approved(source: dict, approvals_root: str | Path | None) -> bool:
    from engine.security.model_scan import remote_code

    return bool(approvals_root and source and remote_code.allowed(Path(approvals_root), source.get("repo", ""),
                                                                  source.get("revision", "")))


def remote_code_trusted(folder: str | Path, approvals_root: str | Path | None) -> bool:
    """True only when the folder's configuration asks for its own code (auto_map) AND the owner's approval of its exact
    repository + commit is active: before_load's trust_remote_code, without scanning the weights again."""
    from engine.security.model_scan import file_scan, remote_code

    path = Path(folder).expanduser()
    if not approvals_root or not path.is_dir() or not file_scan.custom_code(path, [])["needed"]:
        return False
    return _approved(remote_code.source_of(path), approvals_root)
