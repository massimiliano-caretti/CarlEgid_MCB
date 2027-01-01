"""
The screen of `carlegid monitor` (carlegid_cli/monitor.py): one snapshot of GET /api/system/monitor as lines that fit
the terminal. Pure text, no terminal I/O, so it is tested with any size.

  header   version, ready state, uptime, address, the engine's clock
  GPU      each GPU (name, VRAM, utilisation, temperature, power), who holds it (model requests, a generation,
           the background jobs' leases), what is resident (CarlEgid's llama-server, Ollama's models, CarlEgid's or
           another program's, colibrì / vLLM) and, live, the sparklines of VRAM and tokens/s
  CPU      the computer's CPU and RAM, CarlEgid's processes
  TURN     the turns running now (model, engine, phase, live tokens/s, prompt reading speed, tokens so far) and the
           last turns' speeds
  API      the newest /v1 requests (time, method, path, client, status, latency, tokens), newest first
  JOBS     background jobs (indexing, automations...) and the engine calibration
  CLOUD    the coding turns' cloud step, only while it is on: its model, today's spend of the daily budget, the
           reason it could not run now
  BATCH    the `carlegid batch` runs (only when one ran): items done / running / queued, the running ones' branches

A narrow terminal clips every line and drops table columns; a short one shows fewer requests, then cuts the bottom.
A value the engine could not read is "unknown", never a made-up number. Every text that comes from the engine passes
render.terminal_safe (no escape sequence reaches the terminal).
"""

from __future__ import annotations

import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Any

from carlegid_cli.render import terminal_safe

UNKNOWN = "unknown"
STYLES = {"bold": "\033[1m", "dim": "\033[2m", "red": "\033[31m", "green": "\033[32m", "yellow": "\033[33m",
          "cyan": "\033[36m", "title": "\033[1;36m"}
RESET = "\033[0m"
MAX_TURNS, MAX_RESIDENT, MAX_JOBS, MAX_RECENT = 3, 5, 4, 3
PHASES = {"queued": "queued", "loading_model": "loading the model", "reading_prompt": "reading the prompt",
          "thinking": "thinking", "writing": "generating", "working": "working", "done": "done",
          "waiting_permission": "waiting for permission", "waiting_gpu": "waiting for the GPU",
          "compacting": "compacting the context", "verifying": "verifying", "reviewing": "reviewing"}
GENERATING = ("thinking", "writing")
OWNERS = {"carlegid": "CarlEgid's", "other": "another program's", "leaving": "unloading"}
READY_STYLES = {"ready": "green", "degraded": "yellow", "starting": "yellow", UNKNOWN: "dim"}


@dataclass(frozen=True)
class Glyphs:
    spark: str
    full: str
    empty: str
    sep: str
    arrow: str
    degree: str
    dot: str


UNICODE = Glyphs(spark="▁▂▃▄▅▆▇█", full="█", empty="░", sep=" · ", arrow="→", degree="°C", dot="●")
ASCII = Glyphs(spark="_.,-=+*#", full="#", empty="-", sep=" | ", arrow="->", degree="C", dot="*")


@dataclass
class ViewOptions:
    color: bool = False
    glyphs: Glyphs = UNICODE
    requests: int = 10
    address: str = ""
    live: bool = False
    interval: float = 2.0


# --------------------------------------------------------------------------- #
# History (live mode: the sparklines)
# --------------------------------------------------------------------------- #

class History:
    """The last VRAM shares and generation speeds, one point per refresh (None = not known then)."""

    def __init__(self, size: int = 120):
        self.vram: deque[float | None] = deque(maxlen=size)
        self.tokens: deque[float | None] = deque(maxlen=size)

    def add(self, snapshot: dict) -> None:
        self.vram.append(vram_share(snapshot))
        self.tokens.append(generation_speed(snapshot))

    def gap(self) -> None:
        """A refresh that failed: a hole in the lines, the time scale kept."""
        self.vram.append(None)
        self.tokens.append(None)


def vram_share(snapshot: dict) -> float | None:
    """Used VRAM over every GPU whose memory is known, in % (None when none is known)."""
    devices = [d for d in (snapshot.get("gpu") or {}).get("devices") or []
               if d.get("memory_used_mb") is not None and d.get("memory_total_mb") is not None]
    total = sum(d["memory_total_mb"] for d in devices)
    if not total:
        return None
    return 100.0 * sum(d["memory_used_mb"] for d in devices) / total


def generation_speed(snapshot: dict) -> float | None:
    """Tokens/s generated now by every running turn together (0 with no turn generating; None when unknown)."""
    turns = snapshot.get("turns")
    if not turns or turns.get("running") is None:
        return None
    return float(sum(turn.get("step_tokens_per_s") or 0 for turn in turns["running"]
                     if turn.get("phase") in GENERATING))


# --------------------------------------------------------------------------- #
# Formatting
# --------------------------------------------------------------------------- #

def size(mb: Any) -> str:
    if not isinstance(mb, (int, float)):
        return UNKNOWN
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{int(mb)} MB"


def duration(seconds: Any) -> str:
    if not isinstance(seconds, (int, float)):
        return UNKNOWN
    whole = int(seconds)
    if whole < 60:
        return f"{whole}s"
    if whole < 3600:
        return f"{whole // 60}m{whole % 60:02d}s"
    if whole < 86400:
        return f"{whole // 3600}h{whole % 3600 // 60:02d}m"
    return f"{whole // 86400}d{whole % 86400 // 3600:02d}h"


def rate(value: Any) -> str:
    return f"{value:.1f} tok/s" if isinstance(value, (int, float)) else UNKNOWN


def count(value: Any) -> str:
    if not isinstance(value, (int, float)):
        return UNKNOWN
    return f"{value / 1000:.1f}k" if value >= 10000 else f"{int(value):,}"


def kilo(value: Any) -> str:
    """A token count in thousands (5.5k), for the context gauge."""
    if not isinstance(value, (int, float)):
        return UNKNOWN
    return f"{value / 1000:.1f}k" if value >= 1000 else str(int(value))


def latency(ms: Any) -> str:
    if not isinstance(ms, (int, float)):
        return "-"
    return f"{ms / 1000:.1f} s" if ms >= 1000 else f"{int(ms)} ms"


def clock(epoch: Any) -> str:
    return time.strftime("%H:%M:%S", time.localtime(epoch)) if isinstance(epoch, (int, float)) else "--:--:--"


def share_style(percent: float | None) -> str:
    if percent is None:
        return "dim"
    return "red" if percent >= 90 else "yellow" if percent >= 70 else "green"


def bar(percent: float | None, width: int, glyphs: Glyphs) -> str:
    if percent is None or width <= 0:
        return ""
    filled = max(0, min(width, round(width * percent / 100)))
    return " " + glyphs.full * filled + glyphs.empty * (width - filled)        # its own leading space


def sparkline(values: list[float | None], width: int, glyphs: Glyphs, top: float | None = None) -> str:
    """The last `width` values as block characters scaled to `top` (default: their maximum); None is a gap."""
    points = list(values)[-width:] if width > 0 else []
    known = [v for v in points if v is not None]
    high = top if top else (max(known) if known else 0)
    levels = len(glyphs.spark) - 1
    out = []
    for value in points:
        if value is None:
            out.append(" ")
        else:
            out.append(glyphs.spark[max(0, min(levels, round(levels * value / high)))] if high > 0 else glyphs.spark[0])
    return "".join(out)


def _cells(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def clean(value: Any, default: str = UNKNOWN) -> str:
    """An engine text made safe for the terminal (one line)."""
    if value is None or value == "":
        return default
    return terminal_safe(str(value)).replace("\n", " ").replace("\t", " ")


class Line:
    """Styled parts of one screen line, clipped to the width when written."""

    def __init__(self, *parts: tuple[str, str] | str):
        self.parts: list[tuple[str, str]] = []
        for part in parts:
            if isinstance(part, tuple):
                self.add(*part)
            else:
                self.add(part)

    def add(self, text: str, style: str = "") -> "Line":
        if text:
            self.parts.append((text, style))
        return self

    def text(self) -> str:
        return "".join(text for text, _ in self.parts)

    def render(self, width: int, color: bool) -> str:
        out, used = [], 0
        for text, style in self.parts:
            piece = []
            for char in text:
                cells = _cells(char)
                if used + cells > width:
                    break
                piece.append(char)
                used += cells
            chunk = "".join(piece)
            if chunk:
                out.append(f"{STYLES[style]}{chunk}{RESET}" if color and style in STYLES else chunk)
            if len(piece) < len(text):
                break
        return "".join(out)


# --------------------------------------------------------------------------- #
# Sections
# --------------------------------------------------------------------------- #

def header(snapshot: dict | None, options: ViewOptions, error: str) -> list[Line]:
    g = options.glyphs
    line = Line(("CarlEgid monitor", "title"))
    lines = [line]
    if snapshot is None:
        line.add(g.sep + clean(options.address, ""), "dim")
        lines.append(Line(("  " + (error or "waiting for the engine..."), "red" if error else "dim")))
        return lines
    ready = snapshot.get("ready") or {}
    status = clean(ready.get("status"))
    line.add(g.sep + clean(snapshot.get("version")))
    line.add(g.sep).add(f"{g.dot} {status}", READY_STYLES.get(status, "red"))
    line.add(f"{g.sep}up {duration(snapshot.get('uptime_s'))}")
    line.add(g.sep + clean(options.address, ""), "dim").add(g.sep + clock(snapshot.get("time")), "dim")
    problems = ready.get("problems") or {}
    if status not in ("ready", UNKNOWN) and problems:
        lines.append(Line(("  " + "; ".join(f"{clean(k)}: {clean(v, status)}" for k, v in problems.items()),
                           "yellow")))
    if snapshot.get("legacy"):
        lines.append(Line(("  an older engine: fewer details (update CarlEgid for the full monitor)", "yellow")))
    if error:
        lines.append(Line((f"  ! {error} (showing the last snapshot)", "red")))
    return lines


def holders_text(holders: dict | None, glyphs: Glyphs) -> str:
    if holders is None:
        return UNKNOWN
    parts = []
    if holders.get("generation_running"):
        parts.append("a generation has the whole GPU")
    if holders.get("generations_waiting"):
        parts.append(f"{holders['generations_waiting']} generation(s) waiting")
    if holders.get("requests"):
        parts.append(f"{holders['requests']} model request(s)")
    for lease in holders.get("background") or []:
        state = "on the GPU" if lease.get("holding") else "paused"
        if lease.get("asked_to_pause"):
            state += ", asked to pause"
        parts.append(f"{clean(lease.get('holder'))} ({state})")
    return glyphs.sep.join(parts) if parts else "free"


def gpu_section(snapshot: dict, history: History | None, options: ViewOptions, width: int) -> list[Line]:
    g = options.glyphs
    gpu = snapshot.get("gpu") or {}
    devices = gpu.get("devices")
    lines = []
    if not devices:
        lines.append(Line(("GPU  ", "bold"), (UNKNOWN, "dim"), (" (no GPU card read)", "dim")))
    for device in devices or []:
        used, total = device.get("memory_used_mb"), device.get("memory_total_mb")
        share = 100.0 * used / total if isinstance(used, (int, float)) and total else None
        line = Line(("GPU  ", "bold"), clean(device.get("name"), "name unknown"))
        line.add(f"  {'shared' if device.get('unified') else 'VRAM'} {size(used)} / {size(total)}")
        line.add(bar(share, 10 if width >= 90 else 0, g), share_style(share))
        line.add(f" {share:.0f}%" if share is not None else "", share_style(share))
        util = device.get("utilization_pct")
        line.add(f"{g.sep}util {util}%" if util is not None else f"{g.sep}util {UNKNOWN}")
        temp = device.get("temperature_c")
        line.add(f"{g.sep}{temp}{g.degree}" if temp is not None else "", "yellow" if (temp or 0) >= 80 else "")
        power = device.get("power_w")
        line.add(f"{g.sep}{power:.0f} W" if isinstance(power, (int, float)) else "")
        lines.append(line)
    lines.append(Line(("     holds: ", "dim"), holders_text(gpu.get("holders"), g)))
    lines += resident_lines(gpu.get("resident"), snapshot.get("ollama"), g)
    if options.live and history is not None and len(history.vram) > 1:
        span = max(8, min(40, (width - 40) // 2))
        speed = history.tokens[-1] if history.tokens else None
        share = history.vram[-1]
        lines.append(Line(("     VRAM ", "dim"), (sparkline(list(history.vram), span, g, 100.0), "cyan"),
                          f" {share:.0f}%" if share is not None else f" {UNKNOWN}",
                          ("   tok/s ", "dim"), (sparkline(list(history.tokens), span, g), "cyan"),
                          f" {speed:.1f}" if speed is not None else f" {UNKNOWN}"))
    return lines


def resident_lines(resident: list | None, ollama: Any, glyphs: Glyphs) -> list[Line]:
    rows = list(resident or [])
    if not rows:
        known = ollama in ("ok", None)
        text = "no model loaded by CarlEgid or Ollama" if known else f"{UNKNOWN} (Ollama: {clean(ollama)})"
        return [Line(("     resident: ", "dim"), text)]
    lines = []
    for row in rows[:MAX_RESIDENT]:
        owner = row.get("owner")
        line = Line(("     ", ""), (f"{clean(row.get('engine')):<12} ", "cyan"), clean(row.get("model")))
        vram = row.get("vram_mb")
        line.add(f"  {size(vram)} VRAM" if vram is not None else "")
        if row.get("size_mb") and row.get("size_mb") != vram:
            line.add(f" of {size(row['size_mb'])}", "dim")
        line.add(f"  {OWNERS.get(owner, 'owner ' + UNKNOWN)}", "green" if owner == "carlegid" else "yellow")
        if row.get("context"):
            line.add(f"  ctx {count(row['context'])}", "dim")
        lines.append(line)
    if len(rows) > MAX_RESIDENT:
        lines.append(Line((f"     +{len(rows) - MAX_RESIDENT} more", "dim")))
    if ollama not in ("ok", None):
        lines.append(Line((f"     Ollama: {clean(ollama)} (its models are not listed)", "yellow")))
    return lines


def machine_section(snapshot: dict, options: ViewOptions, width: int) -> list[Line]:
    g = options.glyphs
    machine = snapshot.get("machine")
    line = Line(("CPU  ", "bold"))
    if machine is None:
        line.add(UNKNOWN, "dim")
    else:
        cpu, cpus = machine.get("cpu_pct"), machine.get("cpus")
        line.add(f"{cpu:.0f}%" if cpu is not None else UNKNOWN, share_style(cpu))
        line.add(f" of {cpus} CPUs" if cpus else "")
        if machine.get("load_1m") is not None:
            line.add(f"{g.sep}load {machine['load_1m']:.2f}")
        used, total = machine.get("ram_used_mb"), machine.get("ram_total_mb")
        share = 100.0 * used / total if isinstance(used, (int, float)) and total else None
        line.add("    RAM ", "bold").add(f"{size(used)} / {size(total)}")
        line.add(bar(share, 10 if width >= 90 else 0, g), share_style(share))
        line.add(f" {share:.0f}%" if share is not None else "", share_style(share))
    lines = [line]
    processes = snapshot.get("processes")
    own = Line(("     CarlEgid: ", "dim"))
    if processes is None:
        own.add(f"processes {UNKNOWN}")
    else:
        cpu = processes.get("cpu_pct")
        number = processes.get("count", 0)
        own.add(f"{number} process{'' if number == 1 else 'es'}{g.sep}CPU ")
        own.add(f"{cpu:.1f}%" if cpu is not None else UNKNOWN)
        own.add(f"{g.sep}RAM {size(processes.get('rss_mb'))}")
        top = [f"{clean(p.get('name'))} {size(p.get('rss_mb'))}" for p in processes.get("top") or []]
        own.add(f" ({', '.join(top)})" if top else "", "dim")
    lines.append(own)
    return lines


def turn_section(snapshot: dict, options: ViewOptions) -> list[Line]:
    g = options.glyphs
    turns = snapshot.get("turns")
    if turns is None:
        return [Line(("TURN ", "bold"), (UNKNOWN, "dim"))]
    running = turns.get("running")
    if running is None:                                   # an older engine: only how many
        return [Line(("TURN ", "bold"), f"{turns.get('running_count', UNKNOWN)} running",
                     (" (the details need a newer engine)", "dim"))]
    lines = []
    if not running:
        lines.append(Line(("TURN ", "bold"), ("none running", "dim")))
    for turn in running[:MAX_TURNS]:
        lines += turn_lines(turn, g)
    if len(running) > MAX_TURNS:
        lines.append(Line((f"     +{len(running) - MAX_TURNS} more turns", "dim")))
    if turns.get("waiting"):
        lines.append(Line((f"     {turns['waiting']} waiting for a turn slot (at most {turns.get('max_parallel')} "
                           "together)", "yellow")))
    recent = turns.get("recent") or []
    if recent:
        parts = [f"{rate(r.get('tokens_per_s'))} ({clean(r.get('model'))}, {duration(r.get('elapsed_s'))})"
                 for r in recent[:MAX_RECENT]]
        lines.append(Line(("     last turns: ", "dim"), g.sep.join(parts)))
    return lines


def turn_lines(turn: dict, g: Glyphs) -> list[Line]:
    phase = str(turn.get("phase") or "")
    if turn.get("waiting_slot"):
        label = "waiting for a turn slot"
    elif turn.get("waiting_model_s") is not None:         # another chat's answer holds it (model_queue.py)
        label = f"waiting for the model, busy with another chat ({duration(turn['waiting_model_s'])})"
    elif phase.startswith("tool:"):
        label = f"tool {clean(phase[5:])}"
    else:
        label = PHASES.get(phase, clean(phase, "starting"))
    line = Line(("TURN ", "bold"), (clean(turn.get("model")), "cyan"), g.sep + clean(turn.get("engine")),
                g.sep, (label, "green" if phase in GENERATING else "yellow"))
    if phase in GENERATING:
        line.add(f"{g.sep}{rate(turn.get('step_tokens_per_s'))}", "bold")
    line.add(f"{g.sep}{count(turn.get('output_tokens'))} tokens{g.sep}{duration(turn.get('elapsed_s'))}")
    detail = Line(("     prompt ", "dim"), rate(turn.get("prompt_tokens_per_s")),
                  (f"{g.sep}last step ", "dim"), rate(turn.get("tokens_per_s")))
    if turn.get("num_ctx"):
        detail.add(f"{g.sep}context {kilo(turn.get('context_used'))}/{kilo(turn['num_ctx'])}")
    progress = turn.get("progress") or {}
    if progress.get("total"):
        detail.add(f"{g.sep}{progress.get('done')}/{progress['total']}")
    detail.add(f"{g.sep}chat {clean(turn.get('conversation'))}", "dim")
    return [line, detail]


REQUEST_COLUMNS = (("TIME", 8, 0), ("METHOD", 6, 0), ("PATH", 24, 0), ("STATUS", 6, 0), ("LATENCY", 8, 60),
                   ("TOKENS", 11, 72), ("MODEL", 18, 100), ("CLIENT", 18, 88))   # (title, width, shown from width)


def request_section(snapshot: dict, options: ViewOptions, width: int, rows: int) -> list[Line]:
    g = options.glyphs
    requests = snapshot.get("requests")
    if requests is None:
        return [Line(("API  ", "bold"), (UNKNOWN, "dim"))]
    if not requests.get("enabled", True):
        return [Line(("API  ", "bold"), ("request log off (integrations.openai_api.monitor_size: 0)", "dim"))]
    records = requests.get("records") or []
    lines = [Line(("API  ", "bold"), f"/v1 requests: {requests.get('total', UNKNOWN)} since the start",
                  (", newest first" if records else "", "dim"))]
    if not records or rows <= 0:
        if not records:
            lines.append(Line(("     none yet", "dim")))
        return lines
    columns = [column for column in REQUEST_COLUMNS if width >= column[2]]
    lines.append(Line(("     " + " ".join(title.ljust(size_) for title, size_, _ in columns), "dim")))
    for record in records[:rows]:
        method, _, path = clean(record.get("endpoint"), "").partition(" ")
        status = record.get("status") or 0
        tokens = "-"
        if record.get("prompt_tokens") is not None or record.get("completion_tokens") is not None:
            tokens = f"{record.get('prompt_tokens') or 0}{g.arrow}{record.get('completion_tokens') or 0}"
        cells = {"TIME": clock(record.get("started")), "METHOD": method, "PATH": path, "STATUS": str(status or "-"),
                 "LATENCY": latency(record.get("total_ms")), "TOKENS": tokens, "MODEL": clean(record.get("model"), "-"),
                 "CLIENT": clean(record.get("client") or record.get("caller"), "-")}
        line = Line("     ")
        for title, size_, _ in columns:
            text = cells[title]
            text = text if len(text) <= size_ else text[:size_ - 1] + "~"
            style = ("green" if 200 <= status < 300 else "yellow" if status < 500 else "red") if title == "STATUS" \
                else ""
            line.add(text.ljust(size_) + " ", style)
        lines.append(line)
    return lines


def jobs_section(snapshot: dict, options: ViewOptions) -> list[Line]:
    g = options.glyphs
    jobs = snapshot.get("jobs")
    lines = []
    if jobs is None:
        lines.append(Line(("JOBS ", "bold"), (UNKNOWN, "dim")))
    elif not jobs:
        lines.append(Line(("JOBS ", "bold"), ("none running", "dim")))
    for index, job in enumerate((jobs or [])[:MAX_JOBS]):
        line = Line(("JOBS " if index == 0 else "     ", "bold"), (f"{clean(job.get('kind'))} ", "cyan"),
                    clean(job.get("title")))
        if job.get("detail"):
            line.add(f"{g.sep}{clean(job['detail'])}", "dim")
        line.add(f"{g.sep}{duration(job.get('elapsed_s'))}")
        lines.append(line)
    if jobs and len(jobs) > MAX_JOBS:
        lines.append(Line((f"     +{len(jobs) - MAX_JOBS} more", "dim")))
    calibration = snapshot.get("calibration") or {}
    if calibration.get("running"):
        lines.append(Line(("     engine calibration: ", "dim"), clean(calibration.get("model")),
                          f" on {clean(calibration.get('engine'), 'the next engine')}"))
    return lines + cloud_lines(snapshot, g) + batch_lines(snapshot, g)


def batch_lines(snapshot: dict, g: Glyphs) -> list[Line]:
    """BATCH (see the module docstring): nothing while the engine sends no `batches` part."""
    lines = []
    for batch in (snapshot.get("batches") or [])[:2]:
        counts = batch.get("counts") or {}
        done = sum(int(counts.get(state) or 0) for state in ("done", "denied", "failed", "stopped", "not_started"))
        state = {"no_news": "no news from its CLI", "finished": "finished"}.get(str(batch.get("state")), "")
        line = Line(("BATCH ", "bold"), (clean(batch.get("id")), "cyan"),
                    f"{g.sep}{done}/{count(batch.get('total'))} ended{g.sep}{count(batch.get('jobs'))} at once")
        for name, style in (("failed", "red"), ("denied", "yellow")):
            if counts.get(name):
                line.add(f"{g.sep}{counts[name]} {name}", style)
        if state:
            line.add(f"{g.sep}{state}", "yellow" if state.startswith("no") else "dim")
        lines.append(line)
        for item in (batch.get("items") or [])[:MAX_JOBS]:
            lines.append(Line((f"      #{count(item.get('n'))} {clean(item.get('state'))} ", "dim"),
                              clean(item.get("branch"), "")))
    return lines


def cloud_lines(snapshot: dict, g: Glyphs) -> list[Line]:
    """CLOUD (see the module docstring): nothing while the engine sends no `cloud` part (the cloud step is off)."""
    cloud = snapshot.get("cloud")
    if not isinstance(cloud, dict):
        return []
    money = f"{float(cloud.get('spent') or 0):.2f} of {float(cloud.get('budget') or 0):.2f}"
    line = Line(("CLOUD ", "bold"), (clean(cloud.get("model"), "no cloud model"), "cyan"),
                f"{g.sep}today {money} {clean(cloud.get('currency'), '')}".rstrip(),
                f"{g.sep}{count(cloud.get('calls'))} calls")
    if cloud.get("never_leaves"):
        line.add(f"{g.sep}nothing leaves this computer", "yellow")
    elif cloud.get("problem"):
        line.add(f"{g.sep}would not run now: {clean(cloud['problem'])}", "yellow")
    return [line]


# --------------------------------------------------------------------------- #
# The screen
# --------------------------------------------------------------------------- #

def render(snapshot: dict | None, width: int, height: int | None, options: ViewOptions,
           history: History | None = None, error: str = "") -> list[str]:
    """The screen's lines (at most `height` when given, each at most `width - 1` cells: no automatic wrap)."""
    width = max(1, int(width) - 1)
    top = header(snapshot, options, error)
    footer = [Line((f"q or Ctrl-C quits{options.glyphs.sep}refresh every {options.interval:g} s", "dim"))] \
        if options.live else []
    if snapshot is None:
        return [line.render(width, options.color) for line in [*top, *footer]][:height or None]
    before = [*top, *gpu_section(snapshot, history, options, width), *machine_section(snapshot, options, width),
              *turn_section(snapshot, options)]
    after = jobs_section(snapshot, options)
    rows = options.requests
    if height is not None:                     # the requests table gives way first
        fixed = len(before) + len(after) + len(footer) + 2       # + the API title and the table's header
        rows = max(0, min(rows, height - fixed))
    lines = [*before, *request_section(snapshot, options, width, rows), *after]
    if height is not None and len(lines) + len(footer) > height:
        lines = lines[:max(0, height - len(footer))]
    return [line.render(width, options.color) for line in [*lines, *footer]][:height or None]


__all__ = ["ASCII", "History", "UNICODE", "ViewOptions", "render"]
