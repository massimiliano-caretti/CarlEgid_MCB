"""
Smart reduction of long outputs (logs, tracebacks, test results).

The model's context is small: an output cut in the middle loses exactly
the line that matters. Here we keep what is needed to understand an error:
  - in Python tracebacks the library frames (site-packages, standard
    library) are compacted, those of the project and the final exception are kept
  - in outputs that are too long the start, the end and, from the middle
    part, the lines that contain errors or warnings are kept
Terminal hygiene (as in antirez's ds4 agent): command output is data, not
instructions for a terminal, so ANSI escape sequences (colours, cursor motion,
OSC titles/links) and other control bytes are removed before the model sees it.
Long outputs and background logs use ds4's head/tail view, always with the path
of the full log so the model can read it with read_file.
"""

from __future__ import annotations

import re
from pathlib import Path

FRAME_LINE = re.compile(r'^\s*File "([^"]+)", line \d+')
LIBRARY_PATH = re.compile(r"(site-packages|dist-packages|/lib/python3\.\d+/|<frozen |importlib)")
# Multilingual data: the outputs to digest may be written in the user's language, so the Italian words stay
IMPORTANT_LINE = re.compile(r"(error|errore|exception|eccezione|traceback|failed|fallit|warning|assert|panic|fatal|"
                            r"\bE\s{2,}|^FAIL|^ERROR|not found|undefined|denied)", re.IGNORECASE)


def compact_tracebacks(text: str) -> str:
    """
    Replaces the sequences of library frames with a summary line. The LAST library frame before the exception is
    kept: it is the line that raised (live 2026-11-17, chat 00000000: "torch.hub.load(...) ... [3 library frames
    omitted] ... ValueError: not enough values to unpack" hid hub.py's `repo_owner, repo_name = repo.split('/')`,
    and the model never found why YOLO did not load).
    """
    lines = text.splitlines()
    result: list[str] = []
    skipped: list[list[str]] = []                     # the library frames of the current run, each with its lines

    def flush(raising: bool) -> None:
        omitted = len(skipped) - (1 if raising else 0)
        if omitted:
            result.append(f"  ... [{omitted} library frames omitted] ...")
        if raising and skipped:
            result.extend(skipped[-1])
        skipped.clear()

    index = 0
    while index < len(lines):
        line = lines[index]
        match = FRAME_LINE.match(line)
        if match and LIBRARY_PATH.search(match.group(1)):
            frame = [line]
            index += 1
            # the following lines of the frame (code, ^^^^) belong to the same frame
            while index < len(lines) and lines[index].startswith("    ") and not FRAME_LINE.match(lines[index]):
                frame.append(lines[index])
                index += 1
            skipped.append(frame)
            continue
        if skipped:
            flush(raising=not FRAME_LINE.match(line))  # the exception (or the end of a chained one) follows
        result.append(line)
        index += 1
    if skipped:
        flush(raising=True)
    return "\n".join(result)


def smart_truncate(text: str, limit: int) -> str:
    """Shortens keeping the start, the end and the error lines of the middle part."""
    text = compact_tracebacks(text) if "Traceback" in text else text
    if len(text) <= limit:
        return text
    head_budget, tail_budget = int(limit * 0.25), int(limit * 0.5)
    middle_budget = limit - head_budget - tail_budget
    head = text[:head_budget]
    tail = text[-tail_budget:]
    middle = text[head_budget:len(text) - tail_budget]
    important, used = [], 0
    for line in middle.splitlines():
        if IMPORTANT_LINE.search(line) and used + len(line) < middle_budget:
            important.append(line[:300])
            used += len(line) + 1
    omitted = len(middle) - used
    middle_part = ("\n".join(important) + "\n") if important else ""
    return f"{head}\n... [{omitted} characters omitted; error lines kept:]\n{middle_part}...\n{tail}"


# --------------------------------------------------------------------------- #
# Terminal hygiene
# --------------------------------------------------------------------------- #

# CSI (ESC [ ... final), OSC/DCS/APC/PM/SOS strings (ended by BEL or ESC \\), other two-byte escapes
ANSI_SEQUENCE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]"                       # CSI: colours, cursor motion, erase
    r"|\x1b[\]P_^X][^\x07\x1b]*(?:\x07|\x1b\\|$)"     # OSC (titles, hyperlinks), DCS, APC, PM, SOS
    r"|\x1b[ -/]*[0-~]"                               # other escapes (charset selection, keypad modes...)
    r"|\x9b[0-?]*[ -/]*[@-~]"                         # 8-bit CSI
)
# Control characters other than newline and tab (carriage returns are handled apart), DEL and C1 controls
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\x80-\x9f]")


def terminal_safe_text(text: str) -> str:
    """Command output without escape sequences and control bytes; the visible content is kept."""
    if not text:
        return text
    text = ANSI_SEQUENCE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")     # progress bars: every update on its own line
    text = text.replace("\x1b", "")                                # a lone ESC left at the end
    return CONTROL_CHARS.sub("", text)


# --------------------------------------------------------------------------- #
# Head/tail observations (ds4 agent_bash_observation)
# --------------------------------------------------------------------------- #

HEAD_LINES, HEAD_BYTES = 100, 8 * 1024        # first observation: what the command printed first
TAIL_WINDOW_BYTES = 32 * 1024                 # later observations: from the last 32 KiB only
PROGRESS_TAIL_LINES, FINAL_TAIL_LINES = 4, 20


def _cut_utf8(data: bytes, limit: int) -> bytes:
    """At most `limit` bytes, never cutting a UTF-8 character in two."""
    if len(data) <= limit:
        return data
    cut = limit
    while cut > 0 and (data[cut] & 0xC0) == 0x80:
        cut -= 1
    return data[:cut]


def head_view(data: bytes, max_lines: int = HEAD_LINES, max_bytes: int = HEAD_BYTES) -> tuple[str, bool]:
    """First lines of the output (byte-limited: one huge line cannot flood the context); (text, truncated)."""
    chunk = _cut_utf8(data, max_bytes)
    lines = chunk.split(b"\n")
    if len(lines) > max_lines:
        chunk = b"\n".join(lines[:max_lines])
    return terminal_safe_text(chunk.decode("utf-8", errors="replace")), len(chunk) < len(data.rstrip(b"\n"))


def tail_view(data: bytes, max_lines: int, window: int = TAIL_WINDOW_BYTES) -> str:
    """Last lines of the output, looking only at its last `window` bytes."""
    chunk = data[-window:]
    while chunk and (chunk[0] & 0xC0) == 0x80:          # a byte-limited tail may start inside a character
        chunk = chunk[1:]
    lines = terminal_safe_text(chunk.decode("utf-8", errors="replace")).rstrip("\n").split("\n")
    return "\n".join(lines[-max_lines:])


def log_observation(log_path: Path, first: bool, running: bool, label: str = "") -> str:
    """
    View of a background process log: the first observation shows the head, the later ones a short
    tail (4 lines while it runs, 20 when it has ended). The full log path is always given.
    """
    try:
        data = log_path.read_bytes()
    except OSError:
        data = b""
    newlines = data.count(b"\n")
    header = f"{label}output_path={log_path} ({len(data)} bytes, {newlines} lines)"
    if not data:
        return f"{header}\n(no output yet)"
    if first:
        head, truncated = head_view(data)
        if not truncated and not running:
            return f"{header}\n{head}"
        return f"{header}\n<head -{HEAD_LINES} {log_path}>\n{head}\n</head>\n[read the rest with read_file on {log_path}]"
    lines = PROGRESS_TAIL_LINES if running else FINAL_TAIL_LINES
    return f"{header}\n<tail -{lines} {log_path}>\n{tail_view(data, lines)}\n</tail>"


def command_observation(text: str, limit: int, log_path: Path | None = None) -> str:
    """
    Output of a finished command for the model: cleaned of terminal escapes; when it is longer than the limit
    the full text is saved in log_path and the model sees the head, the error lines of the middle and the tail,
    with the path of the full log.
    """
    text = terminal_safe_text(text)
    compacted = compact_tracebacks(text) if "Traceback" in text else text
    if len(compacted) <= limit or log_path is None:
        return smart_truncate(text, limit)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(text, encoding="utf-8")
    except OSError:
        return smart_truncate(text, limit)
    data = compacted.encode("utf-8")
    head, _ = head_view(data, HEAD_LINES, min(HEAD_BYTES, int(limit * 0.35)))
    tail = tail_view(data, FINAL_TAIL_LINES, max(int(limit * 0.4), 256))
    head_lines, tail_lines = head.count("\n") + 1, tail.count("\n") + 1
    all_lines = compacted.split("\n")
    middle = all_lines[head_lines:max(head_lines, len(all_lines) - tail_lines)]
    budget = max(limit - len(head) - len(tail) - 300, 0)
    important, used = [], 0
    for line in middle:
        if IMPORTANT_LINE.search(line) and used + min(len(line), 300) < budget:
            important.append(line[:300])
            used += min(len(line), 300) + 1
    kept = ("error lines kept:\n" + "\n".join(important) + "\n") if important else ""
    return (f"[output of {len(all_lines)} lines, {len(data)} bytes: full log in {log_path} - read it with read_file]\n"
            f"<head>\n{head}\n</head>\n... [{len(middle)} lines omitted; {kept}...]\n<tail -{FINAL_TAIL_LINES}>\n{tail}\n</tail>")
