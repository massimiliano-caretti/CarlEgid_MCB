"""edit_config: one exact replacement in a configuration file, diff shown, backup kept."""

from __future__ import annotations

import difflib
import os
import stat
import tempfile
from pathlib import Path

from engine.domains.computing.sysadmin import commands, configs
from engine.domains.computing.sysadmin.redact import redact
from engine.domains.computing.sysadmin.report import Report

from engine.domains.computing.sysadmin.fixes.common import (
    CONFIG_KINDS_EDITABLE, FixError, Plan, _ps, free_backup_name,
)


# --------------------------------------------------------------------------- #
# Configuration files
# --------------------------------------------------------------------------- #

def _validator(path: Path, kind: str) -> list[str] | None:
    if kind == "systemd unit" and commands.which("systemd-analyze"):
        return ["systemd-analyze", "verify", str(path)]
    if kind == "fstab" and commands.which("findmnt"):
        return ["findmnt", "--verify", "--tab-file", str(path)]
    if kind == "ssh config" and path.name == "sshd_config" and commands.which("sshd"):
        return ["sshd", "-t", "-f", str(path)]
    return None


def _edit_plan(os_name: str, args: dict, workspace: Path | None) -> Plan:
    raw = str(args.get("path") or "").strip()
    find, replace = args.get("find"), args.get("replace")
    if not raw or not isinstance(find, str) or not isinstance(replace, str) or not find:
        raise FixError("edit_config needs path, find (the exact current text) and replace")
    path = Path(os.path.expanduser(raw)).resolve()
    try:
        info = path.stat()
        current = path.read_bytes()
    except PermissionError:
        raise FixError(f"{path} cannot be read without administrator rights: read it with sys_config first") from None
    except OSError as exc:
        raise FixError(f"{path}: {exc}") from None
    if not stat.S_ISREG(info.st_mode) or len(current) > configs.MAX_READ_BYTES or b"\x00" in current[:8192]:
        raise FixError(f"{path} is not a text configuration file")
    kind = configs.kind_of(path, current[:4096])
    if kind not in CONFIG_KINDS_EDITABLE:
        raise FixError(f"{kind} files are not edited by sys_fix")
    try:
        text = current.decode("utf-8") if not current.startswith((b"\xff\xfe", b"\xfe\xff")) else None
    except UnicodeDecodeError:                           # a FixError, never an exception (review 2026-10-29)
        text = None
    if text is None:
        raise FixError("only UTF-8 files are edited (UTF-16 .reg exports and other encodings are read only)")
    if redact(find)[1] or "[masked]" in find:
        raise FixError("the text to find contains a masked secret: choose a text without it")
    count = text.count(find)
    if count != 1:
        raise FixError(f"the text to find occurs {count} times in {path}: it must occur exactly once (add context)")
    new_text = text.replace(find, replace, 1)
    backup = free_backup_name(path)
    diff = list(difflib.unified_diff(text.splitlines(), new_text.splitlines(), str(path), f"{path} (new)",
                                     lineterm="", n=2))
    shown_diff = [redact(line)[0] for line in diff[:60]]
    writable = os.access(path, os.W_OK) and os.access(path.parent, os.W_OK)
    validator = _validator(path, kind)

    def check() -> tuple[bool, Report]:
        report = Report("sys_config", os_name)
        report.source(str(path))
        try:
            now = path.read_bytes().decode("utf-8", errors="replace")    # bytes: CRLF kept (review 2026-10-29)
        except OSError as exc:
            report.fact(f"{path} cannot be read back: {exc}")
            return False, report
        applied = now == new_text
        report.fact(f"{path}: {'the change is in place' if applied else 'the content is NOT the expected one'}; "
                    f"backup {backup} {'kept' if backup.exists() else 'MISSING'}")
        valid = True
        if validator:
            result = commands.run(validator, timeout=30)
            report.source(result.display)
            valid = result.ok
            report.fact(f"{validator[0]} check: " + ("OK" if valid else result.problem()))
        return applied and valid and backup.exists(), report

    staging: dict[str, str] = {}

    def local() -> str:
        try:
            with open(backup, "xb") as handle:          # "x": never overwrites
                handle.write(current)
            os.chmod(backup, stat.S_IMODE(info.st_mode))
            with open(path, "w", encoding="utf-8", newline="") as handle:     # line ends as they are (review 2026-10-29)
                handle.write(new_text)
        except OSError as exc:
            return str(exc)
        return ""

    def cleanup() -> None:
        folder = staging.get("folder")
        if folder:
            for name in os.listdir(folder):
                os.unlink(os.path.join(folder, name))
            os.rmdir(folder)

    steps: list[list[str]] = []
    if not writable:
        folder = tempfile.mkdtemp(prefix="carlegid-sysfix-", dir=str(workspace) if workspace else None)
        staging["folder"] = folder
        staged = Path(folder) / path.name
        staged.write_text(new_text, encoding="utf-8", newline="")
        if os_name == "windows":
            steps = [_ps(f"Copy-Item -LiteralPath {commands.ps_quote(str(path))} -Destination "
                         f"{commands.ps_quote(str(backup))}; Copy-Item -LiteralPath {commands.ps_quote(str(staged))} "
                         f"-Destination {commands.ps_quote(str(path))} -Force")]
        else:
            suffix = backup.name[len(path.name):]
            mode = f"{stat.S_IMODE(info.st_mode):o}"
            steps = [["install", "-b", "-S" if os_name == "linux" else "-B", suffix, "-m", mode,
                      "-o", str(info.st_uid), "-g", str(info.st_gid), str(staged), str(path)]]
    undo = (f"restore the original: copy {backup} back over {path}"
            + (" (cp -p as administrator)" if not writable and os_name != "windows" else ""))
    plan = Plan("edit_config", str(path), steps, not writable, f"one change in {path} ({kind}); the original is "
                f"kept as {backup}", undo, "medium: a wrong setting can stop a service or the boot; the backup "
                "restores it", check, details=["diff:"] + shown_diff,
                local=local if writable else None, cleanup=cleanup if not writable else None, timeout=60)
    return plan
