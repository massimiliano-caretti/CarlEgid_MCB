"""
Background processes of a remote chat (shell_session start / logs / stop / list, PC-3.3): a small supervisor driven
over SSH, nothing installed on the remote host.

  folder   ${XDG_CACHE_HOME:-$HOME/.cache}/carlegid/remote-jobs/<project>/<chat> on the remote host (mode 700):
           <project> a hash of the remote folder, <chat> the chat's id. Per process <name>: .pid, .tok (a random
           token in the process's command line: a reused pid is never taken for it), .cmd, .start, .log (its output),
           .ctr (a container's runtime and name) and .<tok>.exit (its exit code)
  start    one script: `nohup setsid sh -c '"$@"; echo $? > <exit>' <sandbox argv> sh -c <command>` in the folder of
           the call, under the same remote sandbox as run_shell (isolation.py), stdin /dev/null, output to .log; a
           name already running is refused, at most MAX_JOBS running per chat (finished entries beyond it go first)
  list     name, running or ended (exit code), seconds since start, log size, command
  logs     the first time the head of the log, then a short tail (4 lines while it runs, 20 when it ended), or the
           last N lines (1-200) of the last 256 KiB: the views of the local terminal (output_digest.py)
  stop     SIGTERM to its process group, SIGKILL after 5 s, a container removed, its files deleted
  cleanup  close_conversation(): every process of the chat stopped and its folder removed (the chat deleted, unbound or
           moved to another host); stop_all() when CarlEgid stops. Processes of a chat are remembered in this process
           only: after a crash of CarlEgid they keep running until stopped by hand (their folder names them).
"""

from __future__ import annotations

import hashlib
import re
import shlex
import uuid
from dataclasses import dataclass
from typing import Any

from engine.coding.analysis.output_digest import FINAL_TAIL_LINES, PROGRESS_TAIL_LINES, head_view, tail_view
from engine.coding.remote.transport import RemoteTransportError

MAX_JOBS = 16                         # the local terminal keeps 16 finished entries per chat (shell_sessions.py)
MAX_LOG_LINES, TAIL_WINDOW, HEAD_BYTES = 200, 256 * 1024, 8 * 1024
JOB_MARK = "__carlegid_job:"
ALIVE = ("alive() { [ -n \"$1\" ] && kill -0 \"$1\" 2>/dev/null || return 1; [ -r \"/proc/$1/cmdline\" ] || return 0; "
         "tr '\\000' ' ' < \"/proc/$1/cmdline\" | grep -q -F -- \"$2\"; }")
STOP_ONE = ("stopjob() { pid=$(cat \"$D/$1.pid\" 2>/dev/null); tok=$(cat \"$D/$1.tok\" 2>/dev/null)\n"
            "  if alive \"$pid\" \"$tok\"; then\n"
            "    kill -s TERM -- \"-$pid\" 2>/dev/null || kill -s TERM \"$pid\" 2>/dev/null\n"
            "    i=0; while alive \"$pid\" \"$tok\" && [ $i -lt 5 ]; do sleep 1; i=$((i+1)); done\n"
            "    alive \"$pid\" \"$tok\" && \\\n"
            "      { kill -s KILL -- \"-$pid\" 2>/dev/null || kill -s KILL \"$pid\" 2>/dev/null; }\n"
            "  fi\n  if [ -f \"$D/$1.ctr\" ]; then rt=$(sed -n 1p \"$D/$1.ctr\"); ct=$(sed -n 2p \"$D/$1.ctr\")\n"
            "    command -v \"$rt\" >/dev/null 2>&1 && \"$rt\" rm -f \"$ct\" >/dev/null 2>&1; fi\n"
            "  rm -f -- \"$D/$1\".*; }")
STATUS = ("state() { if alive \"$(cat \"$D/$1.pid\" 2>/dev/null)\" \"$(cat \"$D/$1.tok\" 2>/dev/null)\"; then "
          "echo running; "
          "else echo \"ended $(cat \"$D/$1.$(cat \"$D/$1.tok\" 2>/dev/null).exit\" 2>/dev/null || echo '?')\"; fi; }\n"
          "row() { printf '%s\\t%s\\t%s\\t%s\\t' \"$1\" \"$(state \"$1\")\" \"$(( $(date +%s) - $(cat \"$D/$1.start\" "
          "2>/dev/null || date +%s) ))\" \"$(wc -c < \"$D/$1.log\" 2>/dev/null | tr -d ' ')\"; "
          "head -c 300 \"$D/$1.cmd\" 2>/dev/null | tr '\\n\\t' '  '; echo; }")

_STARTED: dict[str, dict[str, Any]] = {}          # chat id -> {remote url: its RemoteWorkspace} where it started some
_OBSERVED: set[tuple[str, str, str]] = set()      # (chat, url, name) whose log head was shown


class JobError(RuntimeError):
    """A refused start / unknown name (the message is for the model, English)."""


@dataclass
class Job:
    name: str
    running: bool
    exit_code: str                   # "" while running, "?" when it was stopped by a signal
    seconds: int
    log_bytes: int
    command: str

    def state(self) -> str:
        if self.running:
            return "running"
        return "ended" + (f" (code {self.exit_code})" if self.exit_code not in ("", "?") else "")


def job_name(raw: Any) -> str:
    """A process name usable as a remote file name ("" = none given)."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", str(raw or "")).strip("_")[:40]


def folder(workspace: Any) -> str:
    """The shell assignment of D, the chat's folder on the remote host (fixed characters only)."""
    project = hashlib.sha256(workspace.root.encode("utf-8")).hexdigest()[:12]
    chat = re.sub(r"[^A-Za-z0-9_-]+", "_", str(workspace.conversation_id))[:64] or "chat"
    return f"D=\"${{XDG_CACHE_HOME:-$HOME/.cache}}/carlegid/remote-jobs/{project}/{chat}\""


def _remember(workspace: Any) -> None:
    _STARTED.setdefault(str(workspace.conversation_id), {})[workspace.address.url] = workspace


def _refusal(result: Any) -> str:
    error = result.stderr.decode("utf-8", errors="replace")
    return error.split(JOB_MARK, 1)[1].split("\n", 1)[0].strip() if JOB_MARK in error else ""


# --------------------------------------------------------------------------- #
# Start, list, logs, stop
# --------------------------------------------------------------------------- #

async def start(workspace: Any, name: str, command: str, cwd: str, prefix: str,
                container: tuple[str, str] | None = None) -> str:
    """Starts the command in the background; returns its pid (JobError when refused)."""
    from engine.coding.remote.workspace import LAUNCH

    token = uuid.uuid4().hex[:16]
    q = shlex.quote
    saved = f"printf '%s\\n%s\\n' {q(container[0])} {q(container[1])} > \"$D/$n.ctr\"\n" if container else ""
    body = (f"p=$(inside {q(cwd)}) || exit 97\ncd -- \"$p\" || exit 97\numask 077\n{folder(workspace)}\n"
            f"mkdir -p -- \"$D\" || exit 1\nn={q(name)}\n{ALIVE}\n"
            f"if alive \"$(cat \"$D/$n.pid\" 2>/dev/null)\" \"$(cat \"$D/$n.tok\" 2>/dev/null)\"; then "
            f"echo '{JOB_MARK}a process named {name} is already running' >&2; exit 95; fi\n"
            "c=0; for f in \"$D\"/*.start; do [ -f \"$f\" ] || continue; j=${f##*/}; j=${j%.start}\n"
            "  alive \"$(cat \"$D/$j.pid\" 2>/dev/null)\" \"$(cat \"$D/$j.tok\" 2>/dev/null)\" && c=$((c+1)); done\n"
            f"[ \"$c\" -ge {MAX_JOBS} ] && {{ echo \"{JOB_MARK}{MAX_JOBS} background processes are already running in "
            "this chat: stop one first\" >&2; exit 95; }\n"
            "rm -f -- \"$D/$n\".*\n"
            f"printf '%s' {q(token)} > \"$D/$n.tok\"; printf '%s\\n' {q(command)} > \"$D/$n.cmd\"; "
            "date +%s > \"$D/$n.start\"\n" + saved + f"{prefix}\n"
            f"set -- sh -c '\"$@\"; echo $? > \"$0.exit\"' \"$D/$n.{token}\" \"$@\" sh -c {q(LAUNCH)} carlegid "
            f"{q(command)} \"$p\"\n"
            "command -v setsid >/dev/null 2>&1 && set -- setsid \"$@\"\n"
            "nohup \"$@\" > \"$D/$n.log\" 2>&1 < /dev/null &\necho $! > \"$D/$n.pid\"\necho \"pid=$!\"\n"
            "e=0; for f in $(cd -- \"$D\" && ls -1t -- *.start 2>/dev/null); do j=${f%.start}; [ \"$j\" = \"$n\" ] && "
            "continue\n  alive \"$(cat \"$D/$j.pid\" 2>/dev/null)\" \"$(cat \"$D/$j.tok\" 2>/dev/null)\" && continue\n"
            f"  e=$((e+1)); [ $e -gt {MAX_JOBS} ] && rm -f -- \"$D/$j\".*; done; exit 0")
    _remember(workspace)
    result = await workspace._run(body, timeout=60, command=True)
    if (refused := _refusal(result)):
        raise JobError(refused)
    if not result.ok:
        raise JobError(f"the background process did not start: {result.stderr.decode('utf-8', 'replace')[-300:]}")
    _OBSERVED.discard((str(workspace.conversation_id), workspace.address.url, name))
    return result.text().strip().rpartition("pid=")[2]


def _jobs(text: str) -> list[Job]:
    jobs = []
    for line in text.splitlines():
        parts = line.split("\t", 4)
        if len(parts) < 5 or not parts[0]:
            continue
        state = parts[1].split(" ", 1)
        jobs.append(Job(parts[0], state[0] == "running", state[1].strip() if len(state) > 1 else "",
                        int(parts[2]) if parts[2].lstrip("-").isdigit() else 0,
                        int(parts[3]) if parts[3].isdigit() else 0, parts[4].strip()))
    return jobs


async def listing(workspace: Any) -> list[Job]:
    script = (f"{folder(workspace)}\n{ALIVE}\n{STATUS}\n"
              "for f in \"$D\"/*.start; do [ -f \"$f\" ] || continue; n=${f##*/}; row \"${n%.start}\"; done; exit 0")
    result = await workspace.transport.run(script, timeout=30, cap=200_000)
    return sorted(_jobs(result.text()), key=lambda job: job.seconds)


async def logs(workspace: Any, name: str, lines: int | None = None) -> str:
    """The view of a process's log (JobError for an unknown name)."""
    key = (str(workspace.conversation_id), workspace.address.url, name)
    first = lines is None and key not in _OBSERVED
    read = f"head -c {HEAD_BYTES}" if first else f"tail -c {TAIL_WINDOW}"
    script = (f"{folder(workspace)}\n{ALIVE}\n{STATUS}\nn={shlex.quote(name)}\n"
              f"[ -f \"$D/$n.start\" ] || {{ echo '{JOB_MARK}no process named {name}' >&2; exit 94; }}\n"
              f"row \"$n\"; echo '{JOB_MARK}log'; {read} \"$D/$n.log\" 2>/dev/null; exit 0")
    result = await workspace.transport.run(script, timeout=30, cap=TAIL_WINDOW + 4096)
    if (refused := _refusal(result)):
        raise JobError(refused)
    head, _, data = result.stdout.partition(f"{JOB_MARK}log\n".encode())
    jobs = _jobs(head.decode("utf-8", errors="replace"))
    if not jobs:
        raise JobError(f"no process named {name}")
    job = jobs[0]
    label = (f"{name} ({job.state()}, for {job.seconds} s) on {workspace.address.target}, "
             f"{job.log_bytes} bytes of output")
    if not data:
        return f"{label}\n(no output yet)"
    if lines is not None:
        count = min(max(int(lines), 1), MAX_LOG_LINES)
        return f"{label}, last {count} lines:\n{tail_view(data, count, TAIL_WINDOW)}"
    _OBSERVED.add(key)
    if first:
        view, cut = head_view(data)
        more = cut or job.log_bytes > len(data)
        return f"{label}\n{view}" + ("\n[more: shell_session logs with lines=N]" if more else "")
    return f"{label}\n{tail_view(data, PROGRESS_TAIL_LINES if job.running else FINAL_TAIL_LINES)}"


async def stop(workspace: Any, name: str) -> bool:
    """Stops the process and removes its files; False = no process with that name."""
    script = (f"{folder(workspace)}\n{ALIVE}\n{STOP_ONE}\nn={shlex.quote(name)}\n"
              "[ -f \"$D/$n.start\" ] || exit 94\nstopjob \"$n\"; exit 0")
    result = await workspace.transport.run(script, timeout=60, cap=20_000)
    _OBSERVED.discard((str(workspace.conversation_id), workspace.address.url, name))
    return result.exit_status == 0


async def _close(workspace: Any) -> None:
    script = (f"{folder(workspace)}\n{ALIVE}\n{STOP_ONE}\n[ -d \"$D\" ] || exit 0\n"
              "for f in \"$D\"/*.start; do [ -f \"$f\" ] || continue; n=${f##*/}; stopjob \"${n%.start}\"; done\n"
              "rm -rf -- \"$D\"; rmdir -- \"${D%/*}\" 2>/dev/null; exit 0")
    await workspace.transport.run(script, timeout=90, cap=20_000)


async def close_conversation(conversation_id: str, keep_url: str = "") -> int:
    """Stops every background process the chat started on a remote host (except on keep_url); returns the hosts."""
    started = _STARTED.get(str(conversation_id), {})
    closed = 0
    for url, workspace in list(started.items()):
        if url == keep_url:
            continue
        try:
            await _close(workspace)
        except RemoteTransportError:
            pass                                       # the host cannot be reached now: its processes stay
        started.pop(url, None)
        closed += 1
    if not started:
        _STARTED.pop(str(conversation_id), None)
    for key in [key for key in _OBSERVED if key[0] == str(conversation_id) and key[1] != keep_url]:
        _OBSERVED.discard(key)
    return closed


async def stop_all() -> int:
    """CarlEgid stops: every remote background process it started goes too."""
    return sum([await close_conversation(conversation_id) for conversation_id in list(_STARTED)])


def started_count() -> int:
    return sum(len(hosts) for hosts in _STARTED.values())
