"""
The update itself (docs/UPDATES.md; the check is engine/app/updates.py): a detached helper, so that CarlEgid can stop
under it, waits until nobody chats (stop_guard.reasons, as the guarded restart), stops CarlEgid, fast-forwards this
copy to EXACTLY the commit the owner saw in the check, starts the new code and asks it its version. When the new code
does not start (or answers with another version) the copy goes back to the commit it had (`git reset --keep`, which
never overwrites a local change) and the old code is started again: the update is undone, its reason kept.
When GitHub's history was rewritten and this copy has no commit of its own (engine/app/updates_rewrite.py, read again
here on the same commits), the fast-forward is replaced by: a safety ref keeping the old history
(refs/carlegid/before-rewrite/<old head>), then `git reset --keep <target>`; the start check and the way back are the
same (the state then carries rewritten and safety_ref).

Going back (way_back, --back): the last update, once done, can be taken back to the commit this copy had, by the same
steps the other way (`git reset --keep`); when that version does not start, the copy returns to the one it left. Only
the code moves, so an update that also migrated a database is not taken back here (docs/UPDATES.md, by hand).

  python -m engine.app.update_apply --target <sha> [--version G:001.0002] [--back]

Its state is <data_dir>/run/update_apply.json: {pid, requested_at, state, target, version, previous, waiting_for,
error, log, back}, state one of waiting | stopping | updating | starting | done | rolled_back | failed | gave_up |
cancelled | not_running. One at a time; a DELETE cancels a waiting one (SIGTERM). The routes take a safety backup
of the data folder before scheduling (engine/api/routes/system/updates.py).
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

from engine.app.updates import said
from engine.core import version as carlegid_version
from engine.core.i18n import msg

STATE_FILE = "update_apply.json"
WAITING, STOPPING, UPDATING, STARTING = "waiting", "stopping", "updating", "starting"
DONE, ROLLED_BACK, FAILED, GAVE_UP, CANCELLED, NOT_RUNNING = ("done", "rolled_back", "failed", "gave_up", "cancelled",
                                                              "not_running")
ACTIVE = (WAITING, STOPPING, UPDATING, STARTING)
CHECK_EVERY_S, MAX_WAIT_S = 20.0, 12 * 3600.0
START_GRACE_S = 60.0
LAUNCHER_TIMEOUT_S = 15.0
START_TIMEOUT_S, VERSION_WAIT_S = 240.0, 60.0
LOG_LINES = 40
NOT_ASKED = {"required": False, "verified": False, "reason": "off"}      # updates.inspect's "no signature asked"


def state_path(data_dir: Path) -> Path:
    return Path(data_dir) / "run" / STATE_FILE


def _write(data_dir: Path, **state) -> dict:
    from engine.core.atomic_write import atomic_write

    path = state_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(state, indent=1))
    return state


def _alive(pid) -> bool:
    from engine.core.platform import os_support

    return isinstance(pid, int) and pid > 0 and os_support.pid_alive(pid)


def status(data_dir: Path) -> dict:
    """The last update's state ({"state": ""} before the first); a helper that died while busy reads as failed, unless
    this copy already is the version it was bringing."""
    try:
        state = json.loads(state_path(data_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"state": ""}
    if state.get("state") in ACTIVE and not _alive(state.get("pid")) \
            and time.time() - float(state.get("requested_at") or 0) > START_GRACE_S:
        if state["state"] in (UPDATING, STARTING) and state.get("version") and \
                state["version"] == carlegid_version.current():
            # the helper was cut (a power failure) after the code was in place: the update is there, not failed
            return {**state, "state": DONE, "running_version": state["version"]}
        state["state"] = CANCELLED if state.get("state") == WAITING else FAILED
        state.setdefault("error", said(msg("The update helper stopped unexpectedly (data/logs/update_apply.log).")))
    return state


def way_back(data_dir: Path, root: Path | None = None) -> dict | None:
    """{target, version, migrated}: the commit this copy had before its last update, while it still stands on that
    update; None when there is none, after going back, or when the copy moved since by other means. migrated: a
    database was migrated since (a pre-migration copy exists), so the data must go back too: by hand."""
    from engine.app.launch import PROJECT_DIR
    from engine.app.updates import git

    last, root = status(data_dir), Path(root or PROJECT_DIR)
    previous = str(last.get("previous") or "")
    if last.get("state") != DONE or last.get("back") or not previous or previous == last.get("target"):
        return None
    code, head = git(root, "rev-parse", "HEAD")
    if code != 0 or head != last.get("target") or git(root, "merge-base", "--is-ancestor", previous, head)[0] != 0:
        return None
    code, version = git(root, "show", f"{previous}:config/VERSION")
    if code != 0:
        return None
    return {"target": previous, "version": version.strip(),
            "migrated": _migrated_since(Path(data_dir), float(last.get("requested_at") or 0))}


def _migrated_since(data_dir: Path, moment: float) -> bool:
    from engine.storage.migration_snapshot import FOLDER, SUFFIX

    return any(copy.stat().st_mtime >= moment for copy in (data_dir / FOLDER).glob(f"*{SUFFIX}"))


def _worker_command(target: str, version: str, back: bool = False) -> list[str]:
    return [sys.executable, "-u", "-m", "engine.app.update_apply", "--target", target, "--version", version,
            *(["--back"] if back else [])]


def _launch_worker(command: list[str]) -> int:
    from engine.core.platform import os_support

    return subprocess.Popen([*command, "--launcher-pid", str(os.getpid())], stdin=subprocess.DEVNULL,
                            stdout=sys.stderr, stderr=subprocess.STDOUT, **os_support.detached_options()).pid


def _spawn(data_dir: Path, target: str, version: str, back: bool = False) -> int:
    from engine.app.launch import PROJECT_DIR
    from engine.core.platform import os_support

    logs = Path(data_dir) / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    command = _worker_command(target, version, back)
    with open(logs / "update_apply.log", "ab") as log:
        if os_support.is_windows():
            # taskkill /T follows parent PIDs even across detached consoles. End the intermediate launcher first.
            launcher = subprocess.run([*command, "--launch-worker"], cwd=PROJECT_DIR, stdin=subprocess.DEVNULL,
                                      stdout=subprocess.PIPE, stderr=log, text=True, check=True,
                                      timeout=LAUNCHER_TIMEOUT_S, creationflags=subprocess.CREATE_NO_WINDOW)
            return int(launcher.stdout.strip())
        return subprocess.Popen(command, cwd=PROJECT_DIR, stdin=subprocess.DEVNULL, stdout=log,
                                stderr=subprocess.STDOUT, **os_support.detached_options()).pid


def schedule(data_dir: Path, target: str, version: str = "", spawn: Callable | None = None, back: bool = False) -> dict:
    """Starts the helper for target (or returns the update already under way); back: target is way_back's."""
    current = status(data_dir)
    if current.get("state") in ACTIVE:
        return current
    waiting = _write(data_dir, pid=None, requested_at=time.time(), state=WAITING, target=target, version=version,
                     waiting_for=[], **({"back": True} if back else {}))
    try:
        pid = (spawn or _spawn)(Path(data_dir), target, version, *((True,) if back else ()))
    except (OSError, ValueError, subprocess.SubprocessError):
        waiting.update(state=FAILED, error=said(msg("The update helper stopped unexpectedly (data/logs/update_apply.log).")))
        return _write(data_dir, **waiting)
    return {**status(data_dir), "pid": pid}


def cancel(data_dir: Path) -> dict:
    current = status(data_dir)
    if current.get("state") == WAITING and _alive(current.get("pid")):
        try:
            os.kill(int(current["pid"]), signal.SIGTERM)
        except OSError:
            pass
        current = _write(data_dir, **{**current, "state": CANCELLED})
    return current


# --------------------------------------------------------------------------- #
# The helper
# --------------------------------------------------------------------------- #

def _log_tail(data_dir: Path) -> list[str]:
    try:
        lines = (Path(data_dir) / "logs" / "engine.log").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    return [line[:300] for line in lines[-LOG_LINES:]]


def _start(root: Path) -> None:
    """The (new) code started by its own launcher, not by this process's copy of launch.py."""
    try:
        subprocess.run([sys.executable, "-m", "engine.launch", "start", "--no-browser"], cwd=root,
                       stdin=subprocess.DEVNULL, timeout=START_TIMEOUT_S, check=False)
    except (OSError, subprocess.SubprocessError):
        pass                                          # the version asked next tells whether it started


def _engine_version(config: dict, wait_s: float = VERSION_WAIT_S) -> str:
    import ssl
    import urllib.request

    from engine.app import launch

    url = launch.health_url(config).removesuffix("/api/health") + "/api/version"
    interface = launch.interface_url(config)
    context = ssl._create_unverified_context()                  # the local self-signed certificate
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=context))
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        try:
            with opener.open(url, timeout=3) as answer:
                version = str(json.loads(answer.read().decode("utf-8") or "{}").get("version") or "")
            if version:
                with opener.open(interface, timeout=3):
                    return version
        except Exception:
            pass
        time.sleep(1.0)
    return ""


def run(config: dict, target: str, version: str = "", root: Path | None = None,
        check_every_s: float = CHECK_EVERY_S, max_wait_s: float = MAX_WAIT_S,
        sleep: Callable[[float], None] = time.sleep, reasons: Callable | None = None, stop: Callable | None = None,
        start: Callable | None = None, running: Callable | None = None, answered: Callable | None = None,
        back: bool = False) -> int:
    from engine.app import launch, stop_guard, updates_rewrite
    from engine.app.updates import git, local_blockers

    root = Path(root or launch.PROJECT_DIR)
    reasons, stop, start = reasons or stop_guard.reasons, stop or launch.stop, start or _start
    running = running or (lambda cfg: launch.is_carlegid_process("engine", launch.read_pid(cfg, "engine")))
    answered = answered or _engine_version
    data_dir = launch.data_dir(config)
    requested = float(status(data_dir).get("requested_at") or time.time())
    base = {"pid": os.getpid(), "requested_at": requested, "target": target, "version": version,
            **({"back": True} if back else {})}

    def note(state: str, **extra) -> dict:
        return _write(data_dir, **base, state=state, **extra)

    code, previous = git(root, "rev-parse", "HEAD")
    if code != 0:
        note(FAILED, error=said(msg("git could not read this copy: {reason}", reason=previous)))
        return 1
    base["previous"] = previous
    code, _ = git(root, "merge-base", "--is-ancestor", *((target, "HEAD") if back else ("HEAD", target)))
    rewritten = None
    if back and code != 0:
        note(FAILED, error=said(msg("This copy has changed since its last update: it cannot go back by itself.")))
        return 1
    if code != 0:                                 # not a step forward: GitHub's history rewritten (the check's rule)?
        rewritten = updates_rewrite.rewrite(root, previous, target)
        if not rewritten:
            note(FAILED, error=said(msg("The checked version is no longer a step forward from this copy: check "
                                        "again.")))
            return 1
        base.update(rewritten=True, safety_ref=updates_rewrite.safety_ref(previous))
    deadline = time.monotonic() + max_wait_s
    while True:
        found = reasons(config)
        if found:
            note(WAITING, waiting_for=found, checked_at=time.time())
            if time.monotonic() >= deadline:
                note(GAVE_UP, waiting_for=found)
                return 1
            sleep(check_every_s)
            continue
        if not running(config):                       # stopped meanwhile: the copy is never changed under nobody
            note(NOT_RUNNING)
            return 1
        # going back: the commit ran here before the update, so its signature is not asked again (nor by the undo below)
        blockers = local_blockers(root, target, signature=NOT_ASKED if back else None)
        if blockers:
            note(FAILED, error=blockers[0], blockers=blockers)
            return 1
        note(STOPPING)
        if stop(config) == stop_guard.BUSY:          # a chat started in between: wait again
            sleep(check_every_s)
            continue
        break
    note(UPDATING)
    if rewritten:                                 # the old history kept under the safety ref, then reset --keep
        code, text = updates_rewrite.follow(root, previous, target)
        if code != 0:
            start(root)
            note(FAILED, error=said(msg("GitHub's rewritten history could not be followed (git reset --keep): "
                                        "{reason}. CarlEgid was started again as it was.", reason=text)))
            return 1
    elif back:
        code, text = git(root, "reset", "--keep", target, timeout=120.0)
    else:
        code, text = git(root, "merge", "--ff-only", "--no-edit", target, timeout=120.0)
    if code != 0:
        start(root)
        note(FAILED, error=said(
            msg("CarlEgid could not go back (git reset --keep): {reason}. It was started again as it was.", reason=text)
            if back else msg("The update could not be applied (git merge --ff-only): {reason}. CarlEgid was "
                             "started again as it was.", reason=text)))
        return 1
    note(STARTING)
    start(root)
    now = answered(config)
    if now and (not version or now == version):
        note(DONE, done_at=time.time(), running_version=now)
        return 0
    # the new code did not start (or another version answers): back to the commit it had, the old code started again
    log = _log_tail(data_dir)
    reason = msg("the new version did not start") if not now else \
        msg("the engine answers {found}, not {expected}", found=now, expected=version)
    stop(config, force=True)
    code, text = git(root, "reset", "--keep", previous, timeout=120.0)
    start(root)
    if code != 0:
        note(FAILED, error=said(msg("The update failed ({reason}) and going back failed too (git reset --keep "
                                    "{commit}: {detail}).", reason=reason, commit=previous[:12], detail=text)),
             log=log)
        return 1
    if back:
        note(FAILED, error=said(msg("The earlier version did not start: CarlEgid is again on the version it had.")),
             log=log, running_version=answered(config))
        return 1
    note(ROLLED_BACK, error=said(msg("The update was undone ({reason}): CarlEgid is back at {commit}.",
                                     reason=reason, commit=previous[:12])), log=log, running_version=answered(config))
    return 1


def main(argv: list[str] | None = None) -> int:
    from engine.app import launch

    parser = argparse.ArgumentParser(prog="python -m engine.app.update_apply",
                                     description="Update CarlEgid to a checked commit once nobody chats.")
    parser.add_argument("--target", required=True)
    parser.add_argument("--version", default="")
    parser.add_argument("--back", action="store_true", help="target is the version before the last update")
    parser.add_argument("--check-every-s", type=float, default=CHECK_EVERY_S)
    parser.add_argument("--max-wait-s", type=float, default=MAX_WAIT_S)
    parser.add_argument("--launch-worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--launcher-pid", type=int, help=argparse.SUPPRESS)
    arguments = parser.parse_args(argv)
    if arguments.launch_worker:
        print(_launch_worker(_worker_command(arguments.target, arguments.version, arguments.back)), flush=True)
        return 0
    if arguments.launcher_pid is not None:
        deadline = time.monotonic() + LAUNCHER_TIMEOUT_S
        while _alive(arguments.launcher_pid):
            if time.monotonic() >= deadline:
                print("The update launcher did not exit.", file=sys.stderr, flush=True)
                return 1
            time.sleep(0.05)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    return run(launch.load_config(), arguments.target, arguments.version, check_every_s=arguments.check_every_s,
               max_wait_s=arguments.max_wait_s, back=arguments.back)


if __name__ == "__main__":
    sys.exit(main())
