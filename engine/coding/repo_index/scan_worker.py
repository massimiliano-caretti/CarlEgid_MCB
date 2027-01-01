"""
A worker process of the repository index's parallel scan (PERF-5c, scan_pool.py): it reads, hashes and extracts the
files it is sent with the very code of a serial build (index_common.read_extract) and sends the results back.

Started by scan_pool with `python -c` (never multiprocessing: its spawn would import the engine's main module again in
every worker). The protocol on stdin / stdout is a frame per message: an 8-byte length, then a pickle (both ends are
this program and its parent: nothing else writes there; the worker's own stray output goes to stderr).

  hello     {sys_path, parent, nice, root, use_tree_sitter, languages, headroom} -> {pid, tree_sitter}
  request   (number, [(relative, size, mtime, known_hash, force), ...]) -> the number (8 bytes) and the pickle of
            (True, [_Extracted | None, ...]), or of (False, "error") when the chunk raised

The worker never outlives the engine: an end of stdin (the parent gone, or done) ends it at its next read, and on
Linux the kernel kills it at once when the thread that started it ends (PR_SET_PDEATHSIG). It runs at a low priority
(nice) and ignores Ctrl+C (the terminal's interrupt reaches the whole group: the engine decides).
"""

from __future__ import annotations

import os
import pickle
import signal
import struct
import sys

HEADER = struct.Struct("!Q")
PR_SET_PDEATHSIG = 1


def write_frame(stream, value) -> None:
    data = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
    stream.write(HEADER.pack(len(data)) + data)
    stream.flush()


def _exactly(stream, size: int) -> bytes | None:
    parts, left = [], size
    while left:
        part = stream.read(left)
        if not part:
            return None                                     # the other end closed
        parts.append(part)
        left -= len(part)
    return b"".join(parts)


def read_raw(stream) -> bytes | None:
    """The next message still pickled, or None at the end of the stream."""
    head = _exactly(stream, HEADER.size)
    return None if head is None else _exactly(stream, HEADER.unpack(head)[0])


def read_frame(stream):
    """The next message, or None at the end of the stream."""
    data = read_raw(stream)
    return None if data is None else pickle.loads(data)


def frame_depth() -> int:
    """Frames on the caller's stack, the caller included (the recursion left to the extraction is matched with it)."""
    frame, depth = sys._getframe(1), 0
    while frame is not None:
        depth += 1
        frame = frame.f_back
    return depth


def _low_priority(increment: int) -> None:
    try:
        os.nice(increment)
    except (AttributeError, OSError):                       # no nice here (Windows: the parent's creation flags)
        pass


def _die_with_parent(parent: int) -> None:
    if sys.platform.startswith("linux"):
        try:
            import ctypes

            ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0)
        except (OSError, AttributeError):
            pass
    if os.getppid() != parent:                              # the parent ended before the line above
        os._exit(0)


def serve(inp, out) -> None:
    hello = read_frame(inp)
    if hello is None:
        return
    sys.path[:] = hello["sys_path"]                         # the parent's modules, exactly
    _low_priority(int(hello["nice"]))
    _die_with_parent(int(hello["parent"]))
    from pathlib import Path

    from engine.coding.repo_index import extractors
    from engine.coding.repo_index.index_common import read_extract

    use_tree_sitter = bool(hello["use_tree_sitter"])
    available = {language: bool(use_tree_sitter and extractors.tree_sitter_available(language))
                 for language in hello["languages"]}
    # the recursion left to an extraction: below the parent's (read_extract + extract run two frames below this one),
    # so a file too deep for the parent is too deep here as well and goes back to the parent (scan_pool)
    sys.setrecursionlimit(max(100, int(hello["headroom"]) + frame_depth() + 2))
    write_frame(out, {"pid": os.getpid(), "tree_sitter": available})
    root = Path(hello["root"])
    while (request := read_frame(inp)) is not None:
        number, jobs = request
        try:
            reply = (True, [read_extract(root / relative, relative, size, mtime, known_hash, force, use_tree_sitter)
                            for relative, size, mtime, known_hash, force in jobs])
        except Exception as exc:                            # the parent does this chunk itself
            reply = (False, f"{type(exc).__name__}: {exc}")
        data = number.to_bytes(8, "big") + pickle.dumps(reply, protocol=pickle.HIGHEST_PROTOCOL)
        out.write(HEADER.pack(len(data)) + data)
        out.flush()


def main() -> None:
    try:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    except (ValueError, OSError):
        pass
    out = os.fdopen(os.dup(1), "wb")                        # the frames' own copy of stdout...
    os.dup2(2, 1)                                           # ... and anything printed goes to stderr
    try:
        serve(os.fdopen(0, "rb"), out)
    except (BrokenPipeError, EOFError, KeyboardInterrupt):
        pass
    os._exit(0)                                             # no cleanup to wait for: nothing is kept
