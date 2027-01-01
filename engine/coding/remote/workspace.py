"""
The operations of a remote workspace, each ONE `sh -c` script over the chat's SSH connection (transport.py).

Every script starts with GUARD: the root is resolved with `pwd -P` and every path the operation touches goes
through `inside` (the deepest existing part of the path resolved with `pwd -P` / `readlink -f`, so a symbolic link
cannot lead out of the root); a path outside, or one that is not absolute, prints a marker and nothing is touched. The paths and patterns are
always single-quoted words (shlex.quote): nothing the model writes is interpreted by the remote shell, except the
command line of run(), which IS a command (run_shell / shell_session: always asked, engine/coding/remote/tools.py).

The workspace also remembers, per chat, the hash of every remote file the chat read (an edit needs a read of the
file as it is now, like the local edit tools) and the folder of the remote terminal (shell_session).
"""

from __future__ import annotations

import fnmatch
import hashlib
import posixpath
import shlex
from dataclasses import dataclass, field
from typing import Any

from engine.coding.remote.address import RemoteAddress, outside_message, relative, resolve
from engine.coding.remote.transport import RemoteResult

MARK = "__carlegid:"
OUTSIDE, MISSING, NOT_FILE, IS_DIR, NO_ROOT = "outside", "missing", "notfile", "isdir", "noroot"
CWD_MARK = "__carlegid_cwd__"
SKIPPED_FOLDERS = (".git", "node_modules", "__pycache__", ".venv", "venv", ".tox", ".mypy_cache", ".pytest_cache",
                   "dist", "build", "target")
MAX_LISTED, MAX_FOUND, MAX_GREP_LINES = 200, 200, 400
# Inside the sandbox: `sh -c LAUNCH carlegid <command> <folder>` goes to the folder and runs the line in bash (or sh)
LAUNCH = ('cd -- "$2" 2>/dev/null; if command -v bash >/dev/null 2>&1; then exec bash -c "$1"; '
          'else exec sh -c "$1"; fi')

GUARD = r"""
R=$(cd -- {root} 2>/dev/null && pwd -P) || {{ echo '__carlegid:noroot' >&2; exit 96; }}
inside() {{
  t=$1; rest=
  case "$t" in /*) ;; *) echo '__carlegid:outside' >&2; exit 97 ;; esac
  while [ ! -e "$t" ] && [ ! -L "$t" ]; do rest="/${{t##*/}}$rest"; t=${{t%/*}}; [ -n "$t" ] || t=/; done
  if [ -d "$t" ] && [ ! -L "$t" ]; then p=$(cd -- "$t" && pwd -P) || exit 97
  else p=$(readlink -f -- "$t" 2>/dev/null) || {{ d=$(cd -- "${{t%/*}}" && pwd -P) || exit 97; p="$d/${{t##*/}}"; }}
  fi
  p="${{p%/}}$rest"
  case "$p" in "$R"|"$R"/*) printf '%s' "$p" ;; *) echo '__carlegid:outside' >&2; exit 97 ;; esac
}}
"""


GUARD_MESSAGES = {
    OUTSIDE: "the path leads outside the remote workspace {url} (a link?): refused",
    NO_ROOT: "the remote folder {url} does not exist any more (or is not readable)",
    MISSING: "not found on the remote host", NOT_FILE: "not a file on the remote host", IS_DIR: "a folder, not a file"}


class RemoteOpError(RuntimeError):
    """A remote operation that failed; the message is for the model (English)."""


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int = 0


@dataclass
class RemoteWorkspace:
    conversation_id: str
    address: RemoteAddress
    transport: Any
    settings: Any
    cwd: str = ""                                            # the remote terminal's folder ("" = the root)
    seen: dict[str, str] = field(default_factory=dict)       # remote path -> sha256 of the bytes the chat read

    @property
    def root(self) -> str:
        return self.address.root

    def path(self, raw: Any, cwd: str | None = None) -> str:
        """The absolute remote path of a tool argument; RemoteOpError when it leaves the root."""
        resolved = resolve(None if raw is None else str(raw), self.root, cwd)
        if resolved is None:
            raise RemoteOpError(outside_message(raw, self.address))
        return resolved

    def _quoted(self, path: str) -> str:
        """The shell word of a path for the guarded scripts: a relative path is taken from the root (as the model
        writes it), one that leaves the root is refused here; the guard refuses anything not absolute anyway (a
        relative path once made its walk up the folders loop for ever)."""
        text = str(path or "")
        return shlex.quote(text if text.startswith("/") else self.path(text))

    def shown(self, path: str) -> str:
        return relative(path, self.root)

    # ------------------------------------------------------------------ the scripts

    def _script(self, body: str) -> str:
        return GUARD.format(root=shlex.quote(self.root)) + body

    async def _run(self, body: str, stdin: bytes | None = None, timeout: float | None = None,
                   cap: int | None = None, command: bool = False) -> RemoteResult:
        """Runs a guarded script; RemoteOpError when the guard refused (for a `command`, only before it started)."""
        limit = float(timeout or getattr(self.settings, "connect_timeout_s", 15) * 4)
        result = await self.transport.run(self._script(body), stdin=stdin, timeout=limit,
                                          cap=cap or int(getattr(self.settings, "output_bytes", 200_000)))
        error = result.stderr.decode("utf-8", errors="replace")
        if MARK in error and (not command or result.exit_status in (96, 97)):
            marker = (error.split(MARK, 1)[1].split() or [""])[0]
            raise RemoteOpError(GUARD_MESSAGES.get(marker, error.strip()[:300]).format(url=self.address.url))
        return result

    # ------------------------------------------------------------------ files

    async def real_root(self) -> str:
        """The root as the remote host resolves it (checks it exists and is a folder)."""
        result = await self._run('printf "%s" "$R"')
        return result.text().strip() or self.root

    async def read(self, path: str, cap: int) -> tuple[bytes, int]:
        """(at most `cap` bytes, the whole size) of a remote file; remembered as read by this chat when complete."""
        q = self._quoted(path)
        result = await self._run(
            f"p=$(inside {q}) || exit 97\n[ -e \"$p\" ] || {{ echo '{MARK}{MISSING}' >&2; exit 98; }}\n"
            f"[ -f \"$p\" ] || {{ echo '{MARK}{NOT_FILE}' >&2; exit 98; }}\n"
            f"wc -c < \"$p\" | tr -d ' '\nhead -c {int(cap)} -- \"$p\"", cap=cap + 64)
        header, _, data = result.stdout.partition(b"\n")
        size = int(header.strip() or b"0") if header.strip().isdigit() else len(data)
        if size <= cap:
            self.seen[path] = hashlib.sha256(data).hexdigest()
        return data, size

    async def exists(self, path: str) -> str:
        """"file", "dir", "other" or "" (missing) of a remote path inside the root."""
        q = self._quoted(path)
        result = await self._run(f"p=$(inside {q}) || exit 97\nif [ -d \"$p\" ]; then echo dir; elif [ -f \"$p\" ]; "
                                 "then echo file; elif [ -e \"$p\" ]; then echo other; else echo; fi")
        return result.text().strip()

    async def write(self, path: str, data: bytes) -> None:
        """Writes a remote file: a new one through a temporary file and mv, an existing one in place (keeps its mode)."""
        q = self._quoted(path)
        result = await self._run(
            f"p=$(inside {q}) || exit 97\n[ -d \"$p\" ] && {{ echo '{MARK}{IS_DIR}' >&2; exit 99; }}\n"
            "mkdir -p -- \"${p%/*}\" || exit 1\nt=\"$p.carlegid-tmp.$$\"\ncat > \"$t\" || { rm -f -- \"$t\"; exit 1; }\n"
            "if [ -f \"$p\" ]; then cat -- \"$t\" > \"$p\" && rm -f -- \"$t\"; else mv -f -- \"$t\" \"$p\"; fi",
            stdin=data)
        if not result.ok:
            raise RemoteOpError(f"cannot write {self.shown(path)}: {result.stderr.decode('utf-8', 'replace')[:300]}")
        self.seen[path] = hashlib.sha256(data).hexdigest()

    async def remove(self, path: str) -> None:
        """Deletes ONE remote file (the undo of a file the chat created; the caller has the user's confirmation)."""
        q = self._quoted(path)
        result = await self._run(f"p=$(inside {q}) || exit 97\n[ -f \"$p\" ] || [ -L \"$p\" ] || exit 0\n"
                                 "rm -f -- \"$p\"")
        if not result.ok:
            raise RemoteOpError(f"cannot delete {self.shown(path)}: {result.stderr.decode('utf-8', 'replace')[:300]}")
        self.seen.pop(path, None)

    def edit_problem(self, path: str, current: bytes) -> str:
        """Why an edit of this remote file is refused now ("" = it may go on): never read, or changed since."""
        known = self.seen.get(path)
        if known is None:
            return f"{self.shown(path)} was not read in this chat: read it first (read_file)"
        if known != hashlib.sha256(current).hexdigest():
            return f"{self.shown(path)} changed on the remote host since it was read: read it again"
        return ""

    # ------------------------------------------------------------------ folders and searches

    async def listing(self, path: str) -> list[Entry]:
        q = self._quoted(path)
        result = await self._run(
            f"p=$(inside {q}) || exit 97\n[ -d \"$p\" ] || {{ echo '{MARK}{MISSING}' >&2; exit 98; }}\nn=0\n"
            "for f in \"$p\"/* \"$p\"/.[!.]* \"$p\"/..?*; do\n  [ -e \"$f\" ] || [ -L \"$f\" ] || continue\n"
            f"  n=$((n+1)); [ $n -gt {MAX_LISTED * 5} ] && break\n"
            "  if [ -d \"$f\" ]; then printf 'd\\t0\\t%s\\n' \"${f##*/}\"; "
            "else printf 'f\\t%s\\t%s\\n' \"$(wc -c < \"$f\" 2>/dev/null | tr -d ' ')\" \"${f##*/}\"; fi\ndone")
        entries = []
        for line in result.text().splitlines():
            kind, _, rest = line.partition("\t")
            size, _, name = rest.partition("\t")
            if name:
                entries.append(Entry(name, kind == "d", int(size) if size.isdigit() else 0))
        return sorted(entries, key=lambda e: (not e.is_dir, e.name.lower()))

    async def find(self, path: str, pattern: str, hidden: bool) -> tuple[list[str], bool]:
        """Files under `path` whose path relative to it matches the glob (dependency / build / hidden folders skipped)."""
        q = self._quoted(path)
        skipped = list(SKIPPED_FOLDERS) + ([] if hidden else [".*"])
        prune = " -o ".join(f"-name {shlex.quote(name)}" for name in skipped)
        result = await self._run(f"p=$(inside {q}) || exit 97\n[ -d \"$p\" ] || {{ echo '{MARK}{MISSING}' >&2; exit 98; }}\n"
                                 f"cd -- \"$p\" && find . -mindepth 1 \\( -type d \\( {prune} \\) \\) -prune -o -type f "
                                 "-print 2>/dev/null | head -n 20000")
        wanted = pattern.strip() or "**/*"
        names = sorted(line[2:] for line in result.text().splitlines() if line.startswith("./"))
        found = [name for name in names if _glob_matches(name, wanted)]
        return found[:MAX_FOUND], len(found) > MAX_FOUND

    async def grep(self, pattern: str, path: str, glob: str, ignore_case: bool, context: int, mode: str) -> list[str]:
        q = self._quoted(path)
        flags = ["-rnIE" if mode == "content" else "-rIE"] + (["-i"] if ignore_case else [])
        flags += {"files": ["-l"], "count": ["-c"]}.get(mode, [f"-C{context}"] if context else [])
        flags += [f"--exclude-dir={name}" for name in SKIPPED_FOLDERS] + ([f"--include={glob}"] if glob else [])
        words = " ".join(shlex.quote(flag) for flag in flags)
        result = await self._run(f"p=$(inside {q}) || exit 97\ncd -- \"$p\" 2>/dev/null || cd -- \"${{p%/*}}\" || exit 1\n"
                                 f"grep {words} -e {shlex.quote(pattern)} -- "
                                 f"\"$(if [ -d \"$p\" ]; then echo .; else echo \"${{p##*/}}\"; fi)\" "
                                 f"2>/dev/null | head -n {MAX_GREP_LINES + 1}")
        lines = [line[2:] if line.startswith("./") else line for line in result.text().splitlines()]
        return [line for line in lines if not (mode == "count" and line.endswith(":0"))]

    # ------------------------------------------------------------------ commands

    async def run(self, command: str, cwd: str, timeout: float, prefix: str | None = None) -> tuple[RemoteResult, str]:
        """Runs a command line in a folder of the workspace: (result, the folder it ended in, inside the root).
        prefix: the remote sandbox's lines that fill "$@" (isolation.py); None = run as it is."""
        q = self._quoted(cwd)
        wrapped = command + f"\n__s=$?; printf '\\n{CWD_MARK}%s\\n' \"$(pwd -P)\" >&2; exit $__s"
        start = (f"if command -v bash >/dev/null 2>&1; then exec bash -c {shlex.quote(wrapped)}; "
                 f"else exec sh -c {shlex.quote(wrapped)}; fi") if prefix is None else \
            f"{prefix}\nexec \"$@\" sh -c {shlex.quote(LAUNCH)} carlegid {shlex.quote(wrapped)} \"$p\""
        result = await self._run(f"p=$(inside {q}) || exit 97\ncd -- \"$p\" || exit 97\n{start}", timeout=timeout,
                                 command=True)
        error, _, tail = result.stderr.decode("utf-8", errors="replace").rpartition(CWD_MARK)
        ended = tail.strip() if tail.strip().startswith("/") else ""
        result.stderr = (error if ended else result.stderr.decode("utf-8", "replace")).rstrip("\n").encode("utf-8")
        landed = posixpath.normpath(ended) if ended else cwd
        return result, landed if landed == self.root or landed.startswith(self.root.rstrip("/") + "/") else cwd

    async def top_names(self) -> list[str]:
        """The names at the root (what run_tests looks at to pick the test command)."""
        return [entry.name for entry in await self.listing(self.root)]


def _glob_matches(name: str, pattern: str) -> bool:
    """find_files' glob on a relative path: '**/' any folders, a pattern without '/' only in the top folder."""
    if pattern in ("**", "**/*"):
        return True
    if "/" not in pattern:
        return "/" not in name and fnmatch.fnmatchcase(name, pattern)
    if pattern.startswith("**/"):
        tail = pattern[3:]
        parts = name.split("/")
        return any(fnmatch.fnmatchcase("/".join(parts[i:]), tail) for i in range(len(parts)))
    return fnmatch.fnmatchcase(name, pattern)
