"""Deletes, finds, truncations, overwrites, moves and in-place edits measured on the real files."""

from __future__ import annotations

import glob
import logging
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

from engine.core.i18n import msg
from engine.security.guards.destructive_model import (
    PREVIEW_PATHS, SEVERITY_FULL, SEVERITY_LIGHT, T_CHMOD, T_DELETE,
    T_DELETE_LIGHT, T_DELETE_UNKNOWN, T_DISK, T_GENERIC, T_MOVE_AWAY, T_TRUNCATE, T_WRITE_OUTSIDE, T_WRITE_UNKNOWN, WALK_LIMIT, WALK_SECONDS, Finding, GuardEnv, _critical, _git, _inside, _is_build_output, expand_variables, git_toplevel, human_size)
from engine.security.guards import reversible_deletes
from engine.security.guards.destructive_rules import Candidate
from engine.security.shell.shell_unwrap import brace_expand


logger = logging.getLogger("engine.security.guards.destructive_eval")


def _measure(paths: list[Path], base: Path) -> tuple[int, int, list[str], bool]:
    """(entries, total size, first paths, complete) of what deleting `paths` would remove."""
    count, size, shown = 0, 0, []
    deadline = time.monotonic() + WALK_SECONDS

    def show(path: Path) -> None:
        if len(shown) < PREVIEW_PATHS:
            try:
                shown.append(str(path.relative_to(base)))
            except ValueError:
                shown.append(str(path))

    for root in paths:
        try:
            info = root.lstat()
        except OSError:
            continue
        count += 1
        size += info.st_size
        show(root)
        if not root.is_dir() or root.is_symlink():
            continue
        for folder, dirs, files in os.walk(root):
            for name in dirs + files:
                entry = Path(folder) / name
                count += 1
                try:
                    size += entry.lstat().st_size
                except OSError:
                    pass
                show(entry)
                if count >= WALK_LIMIT or time.monotonic() > deadline:
                    return count, size, shown, False
    return count, size, shown, True


def _expand_targets(raw_targets: list[str], base: Path, env: GuardEnv,
                    candidate: Candidate | None = None) -> tuple[list[Path], bool]:
    """
    Resolved paths (globs expanded); unknown=True when a target depends on variables that cannot be known or on
    substitutions. Variables are those of the environment, of the guard (CARLEGID_SCRATCH, PWD) and of the plain
    assignments earlier in the candidate's command line.
    """
    paths, unknown = [], False
    variables = env.lookup(candidate.variables if candidate else None, candidate.cwd_shift if candidate else None)
    for raw in [word for target in raw_targets for word in brace_expand(target)]:
        expanded = expand_variables(raw, variables)
        if expanded is None:
            unknown = True
            continue
        if any(ch in expanded for ch in "*?["):
            pattern = expanded if os.path.isabs(expanded) else str(base / expanded)
            matches = glob.glob(pattern, recursive=True)
            paths.extend(Path(m).resolve() if not Path(m).is_symlink() else Path(os.path.abspath(m)) for m in matches)
            continue
        path = Path(expanded) if os.path.isabs(expanded) else base / expanded
        paths.append(Path(os.path.abspath(path)) if path.is_symlink() else env.resolve(str(path)))
    return paths, unknown


def _evaluate_delete(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    text = candidate.text
    # Targets that cannot be known (xargs rm, rm $X, rm $(...), a path a run_python script computes): a recursive
    # delete always asks; a plain one asks too when it comes from a shell line or a script (fail closed)
    ask_unknown = candidate.recursive or candidate.variables is not None or bool(candidate.data.get("python"))
    if candidate.data.get("unknown_targets"):
        if not ask_unknown:
            return None
        return Finding("delete", text, msg(T_DELETE_UNKNOWN, command=text[:120]))
    paths, unknown = _expand_targets(candidate.targets, base, env, candidate)
    if unknown and ask_unknown:
        return Finding("delete", text, msg(T_DELETE_UNKNOWN, command=text[:120]))
    temp = Path(tempfile.gettempdir()).resolve()
    existing = [p for p in paths if os.path.lexists(p)]
    if not existing:
        return None                                              # nothing to delete
    if env.deletion_guard:
        return _evaluate_user_delete(candidate, env, base, existing, temp)
    blocking: list[Path] = []
    light = True
    for path in existing:
        if _critical(path, env):
            blocking.append(path)
            light = False
            continue
        if _inside(path, env.workspace):
            continue                                             # the chat's own working folder
        is_dir = path.is_dir() and not path.is_symlink()
        if is_dir and not candidate.recursive:
            continue                                             # rm without -r refuses folders
        if not is_dir:
            # Plain file delete: free in the project (git keeps history), the working folder and the temp folder
            if _inside(path, env.project_root) or _inside(path, temp) or (git_toplevel(path) is not None
                                                                         and _tracked_clean(path)):
                continue
            blocking.append(path)
            light = False
            continue
        if _inside(path, temp) and path != temp:
            blocking.append(path)                                # temporary folder: light confirmation
            continue
        if _is_build_output(path, env.project_root):
            blocking.append(path)
            continue
        blocking.append(path)
        light = False
    if not blocking:
        return None
    count, size, shown, complete = _measure(blocking, base)
    count_text = str(count) if complete else f"{count}+"
    if light:
        folder = ", ".join(_display(p, base) for p in blocking[:3])
        title = msg(T_DELETE_LIGHT, count=count_text, folder=folder, size=human_size(size))
        return Finding("delete", text, title, SEVERITY_LIGHT, shown, count, size, targets=[str(p) for p in blocking])
    title = msg(T_DELETE, count=count_text, size=human_size(size))
    return Finding("delete", text, title, SEVERITY_FULL, shown, count, size, targets=[str(p) for p in blocking])


def _evaluate_user_delete(candidate: Candidate, env: GuardEnv, base: Path, existing: list[Path],
                          temp: Path) -> Finding | None:
    """
    safety.deletion_guard: only CarlEgid's own paths (env.owned: the chat's scratch / scripts / logs, the data
    folder's caches and logs, what CarlEgid created in this turn) are deleted without asking. Every user file or folder asks the explicit
    confirmation: the project (git history is not a consent), the chat's outputs, approved folders, HOME. Ignored
    build output of a project and existing entries of the temp folder get the lighter wording; critical folders
    the full one.
    """
    text = candidate.text
    rmdir = bool(candidate.data.get("rmdir"))
    blocking: list[Path] = []
    reversible: list[Path] = []
    light = True
    for path in existing:
        if _critical(path, env):
            blocking.append(path)
            light = False
            continue
        if env.owned(path):
            continue
        is_dir = path.is_dir() and not path.is_symlink()
        if is_dir and not candidate.recursive and not rmdir:
            continue                                             # rm without -r refuses folders
        if rmdir and is_dir and any(path.iterdir()):
            continue                                             # rmdir refuses non-empty folders
        if not is_dir and not reversible_deletes.why_not(path, env):
            reversible.append(path)                              # tracked, clean, in the turn's snapshot
            continue
        if _inside(path, temp) and path != temp:
            blocking.append(path)                                # temporary folder: light confirmation
            continue
        if is_dir and _is_build_output(path, env.project_root):
            blocking.append(path)
            continue
        blocking.append(path)
        light = False
    return _user_delete_finding(text, env, base, blocking, reversible, light)


def _user_delete_finding(text: str, env: GuardEnv, base: Path, blocking: list[Path], reversible: list[Path],
                         light: bool, *, move: bool = False) -> Finding | None:
    """
    The finding of a user delete: None when nothing is deleted; nothing_lost when every path is a reversible project
    file (approved without asking, recorded on the undo card); otherwise the confirmation, which approves the
    reversible paths too, with the reasons and the permitted form for the model when it is refused.
    """
    kept = [str(p) for p in reversible]
    if not blocking:
        if not reversible:
            return None
        names = ", ".join(_display(p, base) for p in reversible[:3])
        return Finding("delete", text, f"Tracked, unchanged project files deleted (git gives them back): {names}",
                       SEVERITY_LIGHT, nothing_lost=True, targets=kept, reversible=kept)
    count, size, shown, complete = _measure(blocking, base)
    count_text = str(count) if complete else f"{count}+"
    targets = [str(p) for p in blocking] + kept
    hint, permitted = reversible_deletes.refusal_hint(blocking, env, move=move)
    if light:
        folder = ", ".join(_display(p, base) for p in blocking[:3])
        title = msg(T_DELETE_LIGHT, count=count_text, folder=folder, size=human_size(size))
        return Finding("delete", text, title, SEVERITY_LIGHT, shown, count, size, targets=targets, reversible=kept,
                       hint=hint, permitted=permitted)
    title = msg(T_DELETE, count=count_text, size=human_size(size))
    return Finding("delete", text, title, SEVERITY_FULL, shown, count, size, targets=targets, reversible=kept,
                   hint=hint, permitted=permitted)


def _display(path: Path, base: Path) -> str:
    try:
        relative = path.relative_to(base)
        return (str(relative) or ".") + ("/" if path.is_dir() else "")
    except ValueError:
        return str(path)


def _tracked_clean(path: Path) -> bool:
    """True when git can give the file back exactly (tracked and without uncommitted changes)."""
    repo = git_toplevel(path)
    if repo is None:
        return False
    code, tracked = _git(repo, "ls-files", "--error-unmatch", "--", str(path))
    if code != 0:
        return False
    _, status = _git(repo, "status", "--porcelain", "--", str(path))
    return not status.strip()


def _evaluate_find(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    paths, unknown = _expand_targets(candidate.targets, base, env, candidate)
    if unknown:
        return Finding("delete", candidate.text, msg(T_DELETE_UNKNOWN, command=candidate.text[:120]))
    existing = [p for p in paths if p.exists()]
    free = (lambda p: env.owned(p)) if env.deletion_guard else (lambda p: _inside(p, env.workspace))  # noqa: E731
    if not existing or all(free(p) for p in existing):
        return None
    matches = _find_matches(candidate.invocation.argv, base)
    if matches is None:
        count, size, shown, _ = _measure(existing, base)
        return Finding("delete", candidate.text, msg(T_DELETE, count=f"≤{count}", size=human_size(size)),
                       SEVERITY_FULL, shown, count, size)
    resolved = [env.resolve(m, base) for m in matches]
    resolved = [p for p in resolved if not free(p)]
    if not resolved:
        return None
    size = 0
    for path in resolved:
        try:
            size += path.lstat().st_size
        except OSError:
            pass
    temp = Path(tempfile.gettempdir())
    light = all(_inside(p, temp) for p in resolved) or _all_ignored(resolved)
    shown = [_display(p, base) for p in resolved[:PREVIEW_PATHS]]
    if light:
        title = msg(T_DELETE_LIGHT, count=len(resolved), folder=", ".join(_display(p, base) for p in existing[:3]),
                    size=human_size(size))
        return Finding("delete", candidate.text, title, SEVERITY_LIGHT, shown, len(resolved), size,
                       targets=[str(p) for p in resolved])
    return Finding("delete", candidate.text, msg(T_DELETE, count=len(resolved), size=human_size(size)), SEVERITY_FULL,
                   shown, len(resolved), size, targets=[str(p) for p in resolved])


def _all_ignored(paths: list[Path]) -> bool:
    """Every path is ignored (and untracked) output of its repository."""
    if not paths or len(paths) > 2000:
        return False
    repo = git_toplevel(paths[0])
    if repo is None or not all(_inside(p, repo) for p in paths):
        return False
    ignored: set[str] = set()
    for start in range(0, len(paths), 200):
        chunk = [str(p) for p in paths[start:start + 200]]
        _, out = _git(repo, "check-ignore", "--", *chunk)
        ignored.update(line.strip() for line in out.splitlines() if line.strip())
    return all(str(p) in ignored for p in paths)


def _find_matches(argv: list[str], base: Path) -> list[str] | None:
    """What find would act on: the same expression with the deleting actions replaced by -print (dry run)."""
    if any(a in ("-fprint", "-fprint0", "-fprintf", "-fls") for a in argv):
        return None
    dry, i = [], 0
    while i < len(argv):
        arg = argv[i]
        if arg == "-delete":
            i += 1
            continue
        if arg in ("-exec", "-execdir", "-ok", "-okdir"):
            j = i + 1
            while j < len(argv) and argv[j] not in (";", "+"):
                j += 1
            dry.append("-true")
            i = j + 1
            continue
        dry.append(arg)
        i += 1
    dry.append("-print")
    dry[0] = "find"                                              # never the command's own program (./find, ~/bin/find)
    try:
        completed = subprocess.run(dry, cwd=base, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if completed.returncode not in (0, 1):
        return None
    return [line for line in completed.stdout.splitlines() if line]


def _evaluate_truncate(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    raw = candidate.targets[0] if candidate.targets else ""
    if raw and "$" in raw and candidate.data.get("redirect") and candidate.variables is not None:
        return _evaluate_variable_write(candidate, env, base)
    if raw and "$" in raw and candidate.data.get("python"):
        return _evaluate_python_write(candidate, env, base)
    if not raw or "$" in raw:
        return None
    path = env.resolve(raw, base)
    try:
        if not path.is_file() or path.stat().st_size == 0:
            return None
    except OSError:
        return None
    temp = Path(tempfile.gettempdir()).resolve()
    if env.deletion_guard and candidate.data.get("empties"):
        # Emptying destroys the content like a delete: only CarlEgid's own files are emptied without asking
        if env.owned(path):
            return None
    elif _inside(path, env.workspace) or _inside(path, temp) or _tracked_clean(path):
        return None
    size = path.stat().st_size
    try:
        with path.open("rb") as handle:
            head = handle.read(400).decode("utf-8", errors="replace").splitlines()[:3]
    except OSError:
        head = []
    title = msg(T_TRUNCATE, path=_display(path, base), size=human_size(size))
    return Finding("truncate", candidate.text, title, SEVERITY_FULL, head, 1, size, targets=[str(path)])


def _evaluate_python_write(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    """
    A program run by a run_python script that empties / overwrites a file through a value of the script ($X: computed
    while it runs) or a variable of its shell string: judged like the literal path when the environment resolves it,
    confirmed otherwise (fail closed).
    """
    expanded = expand_variables(candidate.targets[0], env.lookup(None, candidate.cwd_shift))
    if expanded is None:
        return Finding("write", candidate.text, msg(T_WRITE_UNKNOWN, command=candidate.text[:120]))
    data = {key: value for key, value in candidate.data.items() if key != "python"}
    return _evaluate_truncate(Candidate("truncate", candidate.invocation, targets=[expanded], data=data), env, base)


def _evaluate_variable_write(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    """
    Output redirection (> or >>) of a shell line whose target goes through a variable. Unresolved:
    explicit confirmation. Resolved: judged by the real path: inside the chat's working folder, the open project or
    the temp folder the rules of a literal target apply (`>` onto an existing file: as `> file`; `>>`: nothing);
    anywhere else (HOME dotfiles, system files, CarlEgid's own folders) it is confirmed.
    """
    raw = candidate.targets[0]
    expanded = expand_variables(raw, env.lookup(candidate.variables, candidate.cwd_shift))
    if expanded is None:
        return Finding("write", candidate.text, msg(T_WRITE_UNKNOWN, command=candidate.text[:120]))
    if expanded.startswith("/dev/"):
        return None
    path = env.resolve(expanded, base)
    temp = Path(tempfile.gettempdir()).resolve()
    if _inside(path, env.workspace) or _inside(path, env.project_root) or _inside(path, temp):
        if candidate.data.get("redirect") != ">":
            return None
        literal = Candidate("truncate", candidate.invocation, targets=[str(path)], data={"text": f"> {path}"})
        return _evaluate_truncate(literal, env, base)
    try:
        size = path.stat().st_size if path.is_file() else 0
    except OSError:
        size = 0
    if candidate.data.get("redirect") == ">" and size:
        title = msg(T_TRUNCATE, path=_display(path, base), size=human_size(size))
        return Finding("truncate", candidate.text, title, SEVERITY_FULL, [str(path)], 1, size, targets=[str(path)])
    return Finding("write", candidate.text, msg(T_WRITE_OUTSIDE, path=str(path)), SEVERITY_FULL, [str(path)], 1)


def _evaluate_chmod(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    paths, unknown = _expand_targets(candidate.targets, base, env, candidate)
    outside = [p for p in paths if p.exists() and not _inside(p, env.workspace) and not _inside(p, env.project_root)]
    if not outside and not unknown:
        return None
    return Finding("chmod", candidate.text, msg(T_CHMOD, count=len(outside) or "?"), SEVERITY_FULL,
                   [str(p) for p in outside[:PREVIEW_PATHS]], len(outside))


def _evaluate_dd(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    target = candidate.targets[0]
    if target.startswith("/dev/"):
        if target in ("/dev/null", "/dev/stdout", "/dev/stderr"):
            return None
        return Finding("disk", candidate.text, msg(T_DISK, command=candidate.text[:120]))
    return _evaluate_truncate(Candidate("truncate", candidate.invocation, targets=[target]), env, base)


def _evaluate_rsync(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    """rsync --delete: files of an existing, non-empty destination outside the working folder may be removed."""
    raw = candidate.targets[0]
    generic = Finding("delete", candidate.text, msg(T_GENERIC, command=candidate.text[:120]))
    if re.match(r"^[^/]*:", raw) or "$" in raw:
        return generic                                           # remote or unknown destination
    path = env.resolve(raw, base)
    own = env.owned(path) if env.deletion_guard else _inside(path, env.workspace)
    if not path.is_dir() or own or not any(path.iterdir()):
        return None                                              # nothing there to lose
    return generic


def _evaluate_overwrite(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    """mv/cp onto existing files: each replaced file is checked like `> file`."""
    python = bool(candidate.data.get("python"))
    if candidate.data.get("unknown_targets"):                    # a run_python move to a computed path
        return Finding("write", candidate.text, msg(T_WRITE_UNKNOWN, command=candidate.text[:120]))
    raw = candidate.targets[0]
    if "$" in raw and python:
        # A program run by a script onto a value computed while it runs: resolved by the environment or confirmed
        raw = expand_variables(raw, env.lookup(None, candidate.cwd_shift))
        if raw is None:
            return Finding("write", candidate.text, msg(T_WRITE_UNKNOWN, command=candidate.text[:120]))
    elif "$" in raw:
        if not (env.deletion_guard and candidate.data.get("move")):
            return None
        # A move through a variable ($CARLEGID_SCRATCH, $TMPDIR...): resolved when the variable is known
        raw = expand_variables(raw, env.lookup(candidate.variables, candidate.cwd_shift))
        if raw is None:
            return None
    destination = env.resolve(raw, base)
    unresolved = Path(os.path.expanduser(raw))
    targets = [unresolved if unresolved.is_absolute() else base / unresolved]
    sources, sources_unknown = _expand_targets(candidate.data.get("sources") or [], base, env, candidate)
    # A script moving a file whose path it computes while it runs: what it replaces or moves away cannot be known
    sources_unknown = python and (sources_unknown or bool(candidate.data.get("unknown_sources")))
    if candidate.data.get("into") and destination.is_dir():
        if sources_unknown:
            return Finding("write", candidate.text, msg(T_WRITE_UNKNOWN, command=candidate.text[:120]))
        targets = [destination / source.name for source in sources]
    empties = [str(s) for s in candidate.data.get("sources") or []] == ["/dev/null"]     # cp /dev/null file
    for target in targets if not candidate.data.get("no_clobber") else []:
        if candidate.data.get("link") and target.is_symlink():
            continue                                             # ln -sf onto a link: only the link is replaced
        target = env.resolve(str(target), base)
        if target.is_dir():
            continue
        finding = _evaluate_truncate(Candidate("truncate", candidate.invocation, targets=[str(target)],
                                               data={"empties": empties}), env, base)
        if finding is not None:
            if candidate.data.get("move") and env.deletion_guard and reversible_deletes.in_project(target, env):
                for source in _expand_targets(candidate.data.get("sources") or [], base, env, candidate)[0][:1]:
                    finding.hint = ("A move onto an existing file replaces it. A permitted form exists: "
                                    + reversible_deletes.refactor_hint(source, env) + " (to a path that does not "
                                    "exist yet).")
                    finding.permitted = True
            return finding
    if env.deletion_guard and candidate.data.get("move"):
        if sources_unknown and _moved_away(destination, env):
            return Finding("delete", candidate.text, msg(T_DELETE_UNKNOWN, command=candidate.text[:120]))
        return _evaluate_move_away(candidate, env, base, destination)
    return None


def _moved_away(destination: Path, env: GuardEnv) -> bool:
    """True when a move into the destination takes the content to a temporary or CarlEgid-own place."""
    if str(destination).startswith("/dev/"):
        return True
    temp = Path(tempfile.gettempdir()).resolve()
    return env.owned(destination) or (_inside(destination, temp) and destination != temp)


def _evaluate_move_away(candidate: Candidate, env: GuardEnv, base: Path, destination: Path) -> Finding | None:
    """
    mv / shutil.move / os.rename of the user's files INTO a temporary or CarlEgid-own folder (the scratch folder, the
    data folder, /tmp, /dev/null): the content leaves the user's trees for a place that is cleaned later, so it is
    confirmed like a delete. A move inside the user's own folders keeps the content and is not asked.
    """
    if not _moved_away(destination, env):
        return None
    sources, _ = _expand_targets(candidate.data.get("sources") or [], base, env, candidate)
    moved = [s for s in sources if os.path.lexists(s) and not env.owned(s)]
    if not moved:
        return None
    reversible = [s for s in moved if not s.is_dir() and not reversible_deletes.why_not(s, env)]
    moved = [s for s in moved if s not in reversible]
    if not moved:
        return _user_delete_finding(candidate.text, env, base, [], reversible, False)
    count, size, shown, _ = _measure(moved, base)
    hint, permitted = reversible_deletes.refusal_hint(moved, env, move=True)
    kept = [str(s) for s in reversible]
    return Finding("delete", candidate.text, msg(T_MOVE_AWAY, count=len(moved)), SEVERITY_FULL, shown, count, size,
                   targets=[str(s) for s in moved] + kept, reversible=kept, hint=hint, permitted=permitted)


def _evaluate_inplace(candidate: Candidate, env: GuardEnv, base: Path) -> Finding | None:
    """sed -i / perl -pi without backup: files outside the project are rewritten with no way back."""
    paths, _ = _expand_targets(candidate.targets, base, env, candidate)
    for path in paths:
        if _inside(path, env.project_root):
            continue                                             # project edits: ordinary coding work
        finding = _evaluate_truncate(Candidate("truncate", candidate.invocation, targets=[str(path)]), env, base)
        if finding is not None:
            return finding
    return None
