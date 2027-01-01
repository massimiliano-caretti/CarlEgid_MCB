"""
Is a local connection coming from a process CarlEgid shut in its sandbox? (2026-11-28, security review gap #1.)

From this computer, a request with nobody signed in counts as the owner (access_policy.py). A program CarlEgid runs
in its sandbox (a package install or an app check with the network on, a sandboxed MCP server) could otherwise reach
the engine on 127.0.0.1 and act as the owner: answer its own permission dialogs, start turns. MCP Inspector's
CVE-2025-49596 and Claude Code's network proxy close the same door.

On Linux, bubblewrap gives the sandbox its own PID namespace (--unshare-pid). For a loopback TCP connection,
sandboxed(client, server) finds the socket in /proc/net/tcp{,6} (the row whose local end is the client's address and
port and whose remote end is the server's), then looks for its owner only among the processes whose PID namespace
differs from the engine's: those are the sandboxed ones, a handful, so a check costs about a millisecond and nothing
grows with the number of programs open. True = refuse the owner's powers to that connection.

That millisecond is about a hundred small reads, and after each one the thread asks for Python's lock again: with three
busy threads the same check took 57 ms, 824 ms at worst, and it was 474 of the 728 pauses of the event loop in the log
(2026-12-31). So the kernel is asked first whether the engine has any child at all (one call, 0.03 ms: no child, no
sandbox); with children the network gate reads /proc in a thread (access_policy.read_sandbox).

Elsewhere (macOS Seatbelt, Windows) there is no PID namespace to tell: always False, as before. Any error reading
/proc is False too: a check that cannot read never locks the owner out of their own computer. Standard library only
(the interface server uses it as well).
"""

from __future__ import annotations

import ipaddress
import os
import sys
from pathlib import Path

PROC = Path("/proc")
WALL = 0x40000000               # __WALL: children of every kind, however they were started


def _hex_endpoint(address: str, port: int) -> set[str]:
    """The /proc/net/tcp spellings of address:port (IPv4, and IPv6 including the v4-mapped form)."""
    ip = ipaddress.ip_address(address)
    spellings = set()
    if ip.version == 4:
        spellings.add(f"{int.from_bytes(ip.packed, 'little'):08X}:{port:04X}")
        mapped = ipaddress.IPv6Address(f"::ffff:{ip}")
        spellings.add(_v6(mapped.packed, port))
    else:
        spellings.add(_v6(ip.packed, port))
        if ip.ipv4_mapped is not None:
            spellings.add(f"{int.from_bytes(ip.ipv4_mapped.packed, 'little'):08X}:{port:04X}")
    return spellings


def _v6(packed: bytes, port: int) -> str:
    """/proc/net/tcp6 writes each 32-bit word in host order (little-endian on x86 and ARM)."""
    words = [int.from_bytes(packed[i:i + 4], "little") for i in range(0, 16, 4)]
    return "".join(f"{word:08X}" for word in words) + f":{port:04X}"


def socket_inode(client: tuple[str, int], server: tuple[str, int], proc: Path = PROC) -> int | None:
    """The inode of the TCP socket whose local end is `client` and remote end `server` (None = not found)."""
    local, remote = _hex_endpoint(*client), _hex_endpoint(*server)
    tables = ("tcp", "tcp6") if ipaddress.ip_address(client[0]).version == 4 else ("tcp6", "tcp")
    for table in tables:
        try:
            text = (proc / "net" / table).read_text()
        except OSError:
            continue
        for spelling in local:                       # a substring search first: no split of every row
            start = text.find(f" {spelling} ")
            while start != -1:
                line_start = text.rfind("\n", 0, start) + 1
                line_end = text.find("\n", start)
                fields = text[line_start:line_end if line_end != -1 else None].split()
                if len(fields) > 9 and fields[1] == spelling and fields[2] in remote:
                    return int(fields[9])
                start = text.find(f" {spelling} ", start + 1)
    return None


def _namespace(pid: str, proc: Path) -> str:
    try:
        return os.readlink(proc / pid / "ns" / "pid")
    except OSError:
        return ""


def _children(pid: str, proc: Path) -> list[str]:
    found: list[str] = []
    try:
        for task in os.listdir(proc / pid / "task"):
            try:
                found += (proc / pid / "task" / task / "children").read_text().split()
            except OSError:
                continue
    except OSError:
        pass
    return found


def childless() -> bool:
    """This process has no child, running or ended (Linux; False when it cannot tell). Nothing is reaped."""
    try:
        os.waitid(os.P_ALL, 0, os.WEXITED | os.WNOHANG | os.WNOWAIT | WALL)
    except ChildProcessError:
        return True
    except (AttributeError, OSError):
        pass
    return False


def _descendants(root: str, proc: Path) -> list[str] | None:
    """Every process below `root` (None when the kernel has no task/<tid>/children: scan everything instead)."""
    if proc == PROC and root == str(os.getpid()) and childless():
        return []
    if not (proc / root / "task").is_dir() or not any((proc / root / "task").glob("*/children")):
        return None
    seen, queue = [], [root]
    while queue and len(seen) < 4096:
        current = queue.pop()
        for child in _children(current, proc):
            if child not in seen:
                seen.append(child)
                queue.append(child)
    return seen


def sandboxed_pids(proc: Path = PROC, root: str | None = None) -> list[str]:
    """
    The processes in another PID namespace than this one's. root: only that process's descendants (the engine's own
    sandboxes: a few processes to read, about 0.2 ms); None = every process of the computer (a few ms).
    """
    own = _namespace("self", proc)
    if not own:
        return []
    candidates = _descendants(root, proc) if root else None
    if candidates is None:
        try:
            candidates = [pid for pid in os.listdir(proc) if pid.isdigit()]
        except OSError:
            return []
    found = []
    for pid in candidates:
        namespace = _namespace(pid, proc)
        if namespace and namespace != own:
            found.append(pid)
    return found


def _owns(pid: str, inode: int, proc: Path) -> bool:
    target = f"socket:[{inode}]"
    try:
        for fd in os.listdir(proc / pid / "fd"):
            try:
                if os.readlink(proc / pid / "fd" / fd) == target:
                    return True
            except OSError:
                continue
    except OSError:
        return False
    return False


def sandboxed(client: tuple[str, int], server: tuple[str, int], proc: Path = PROC, root: str | None = None) -> bool:
    """
    True when the loopback connection client -> server belongs to a sandboxed process (Linux only). root: look only
    among that process's descendants (the engine passes its own pid: its sandboxes are its children).
    """
    if not sys.platform.startswith("linux"):
        return False
    try:
        if not ipaddress.ip_address(client[0]).is_loopback and not _mapped_loopback(client[0]):
            return False
        candidates = sandboxed_pids(proc, root)
        if not candidates:                          # no sandbox runs now (the usual case): nothing more to read
            return False
        inode = socket_inode((client[0], int(client[1])), (server[0], int(server[1])), proc)
        return bool(inode) and any(_owns(pid, inode, proc) for pid in candidates)
    except (OSError, ValueError):
        return False


def spawned_by(client: tuple[str, int], server: tuple[str, int], root: str, proc: Path = PROC) -> bool:
    """
    True when the loopback connection client -> server belongs to a process started below `root` (the engine passes
    its own pid: an agent's shell, a connector's server, a program it opened), sandboxed or not (Linux only). DESK-14:
    such a program is a secondary agent, never the owner resuming his desktop. False when it cannot tell.
    """
    if not sys.platform.startswith("linux"):
        return False
    try:
        if not ipaddress.ip_address(client[0]).is_loopback and not _mapped_loopback(client[0]):
            return False
        below = _descendants(str(root), proc)
        if not below:                               # no child at all (or no children files): nothing to own it
            return False
        inode = socket_inode((client[0], int(client[1])), (server[0], int(server[1])), proc)
        return bool(inode) and any(_owns(pid, inode, proc) for pid in below)
    except (OSError, ValueError):
        return False


def _mapped_loopback(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return ip.version == 6 and ip.ipv4_mapped is not None and ip.ipv4_mapped.is_loopback


__all__ = ["childless", "sandboxed", "sandboxed_pids", "socket_inode", "spawned_by"]
