"""
What the desktop agent can do on this computer, checked, never assumed (DESK-01): the capability inventory, the
doctor and the guided setup. Imported on use only (the doctor route, `python -m engine.tools.desktop.capabilities`,
the demo), never at start-up. Read only: nothing is started, captured, listened to or installed, no model is called;
the only programs run are version and presence probes (`tesseract --list-langs`, a Python importing gi).

Each line: id, group, title, status, detail, fix.

  available       checked here and working
  unavailable     not here: `fix` says how to enable it, or why it cannot be (a platform limit, a pending decision)
  not_verified    built behind fakes or not built yet for this platform: never claimed (DESK-15)
  off             here, but its switch is off (the switch is named)

Platforms: Linux X11 is checked in full; GNOME on Wayland is checked for what reaches XWayland windows and the
accessibility bus, and reports honestly what it cannot do (no click-through overlay without CarlEgid's GNOME Shell
extension: DESK-D1; no physical-input origin, so no direct control: DESK-D2); KDE / wlroots Wayland, Windows and macOS are reported "not verified". The
"platform" lines are the capability matrix of DESK-15 (platforms/: real / simulated / absent / not_verified per
capability), from which background and direct are offered.

    python -m engine.tools.desktop.capabilities [--json]
"""

from __future__ import annotations

import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Mapping

AVAILABLE, UNAVAILABLE, NOT_VERIFIED, OFF = "available", "unavailable", "not_verified", "off"
SYMBOLS = {AVAILABLE: "✔", UNAVAILABLE: "✖", NOT_VERIFIED: "?", OFF: "·"}
DEMO = "python -m engine.tools.desktop.demo"


@dataclass(frozen=True)
class Line:
    id: str
    group: str
    title: str
    status: str
    detail: str = ""
    fix: str = ""


def session_kind(env: Mapping[str, str]) -> tuple[str, str]:
    """(x11 | wayland | none | other, the desktop's name)."""
    desktop = env.get("XDG_CURRENT_DESKTOP", "") or env.get("DESKTOP_SESSION", "")
    if sys.platform.startswith("linux"):
        if env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland":
            return "wayland", desktop
        if env.get("DISPLAY"):
            return "x11", desktop
        return "none", desktop
    return "other", platform.system()


def _gnome(desktop: str) -> bool:
    return "gnome" in desktop.lower()


def _gnome_overlay(env: Mapping[str, str]) -> bool:
    """The socket of CarlEgid's GNOME Shell extension (overlay_gnome.py; checked there before any use)."""
    runtime = env.get("XDG_RUNTIME_DIR", "")
    return bool(runtime) and os.path.lexists(os.path.join(runtime, "carlegid-overlay", "overlay.sock"))


def _ydotoold(env: Mapping[str, str]) -> bool:
    runtime = env.get("XDG_RUNTIME_DIR", "")
    candidates = [env.get("YDOTOOL_SOCKET", ""), f"{runtime}/.ydotool_socket" if runtime else "", "/tmp/.ydotool_socket"]
    return any(path and Path(path).exists() for path in candidates)


def _tesseract_languages(which: Callable) -> list[str]:
    if not which("tesseract"):
        return []
    try:
        done = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    return [line.strip() for line in (done.stdout + done.stderr).splitlines()[1:] if line.strip()]


def _memory_gb() -> float:
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except (OSError, ValueError, IndexError):
        pass
    return 0.0


def _capture_devices() -> int:
    """Microphones the kernel lists (ALSA capture devices): counted from /dev/snd, none is opened."""
    try:
        return sum(1 for item in Path("/dev/snd").iterdir() if item.name.startswith("pcmC") and item.name.endswith("c"))
    except OSError:
        return 0


def _installed(module: str) -> bool:
    try:
        return importlib.util.find_spec(module) is not None
    except (ImportError, ValueError):
        return False


def inventory(settings=None, env: Mapping[str, str] | None = None, which: Callable[[str], str | None] = shutil.which,
              *, atspi_where: Callable[[], str] | None = None, xinput2: Callable[[], bool] | None = None,
              tesseract_languages: Callable[[], list[str]] | None = None) -> list[Line]:
    """Every capability line of this computer (the callables replace the probes in tests)."""
    env = os.environ if env is None else env
    kind, desktop = session_kind(env)
    section = getattr(settings, "desktop_agent", None)
    lines: list[Line] = []
    add = lines.append

    # ---- the platform
    if kind == "other":
        name = platform.system()
        add(Line("platform", "system", "Platform", NOT_VERIFIED, f"{name}: the desktop agent is built for Linux; "
                 f"{name} support (UI Automation / Accessibility, native capture) is behind fakes only",
                 "DESK-15 / DESK-LIVE-OS: a real check on that system"))
        lines.extend(platform_lines(env))
        return lines
    session_word = {"x11": "X11", "wayland": "Wayland", "none": "no graphical session"}[kind]
    add(Line("session", "system", "Desktop session", AVAILABLE if kind != "none" else UNAVAILABLE,
             f"{session_word}{(' on ' + desktop) if desktop else ''}",
             "" if kind != "none" else "start CarlEgid from a graphical session (DISPLAY or WAYLAND_DISPLAY)"))
    wayland = kind == "wayland"
    other_wayland = wayland and not _gnome(desktop)
    xwayland = wayland and bool(env.get("DISPLAY"))

    # ---- capture
    if kind == "x11" or xwayland:
        add(Line("capture.screen", "capture", "Screen and window capture (X11)", AVAILABLE if _installed("mss") else
                 UNAVAILABLE, "mss through X11" + (" (on Wayland: XWayland windows only; native windows show black)"
                                                  if xwayland else ""), "" if _installed("mss") else
                 "pip install mss in CarlEgid's environment"))
    else:
        add(Line("capture.screen", "capture", "Screen and window capture", UNAVAILABLE, "no X11 display",
                 "start from a graphical session"))
    if wayland:
        add(Line("capture.portal", "capture", "Wayland screen sharing (portal ScreenCast + PipeWire)", NOT_VERIFIED,
                 "built (DESK-06), never verified live: it needs the owner's consent in the desktop's own dialog, "
                 "never asked until the owner decides (DESK-D1); the browser's screen sharing is the fallback", ""))
    capture_one = which("xdotool") and (which("import") or which("maim"))
    add(Line("capture.one_window", "capture", "One chosen window alone", AVAILABLE if capture_one and not wayland
             else UNAVAILABLE, "xdotool with ImageMagick import or maim" if capture_one else "missing",
             "" if capture_one and not wayland else ("Wayland: only the compositor or the browser's window picker "
                                                    "captures one window" if wayland else
                                                    "sudo apt install xdotool imagemagick")))

    # ---- input
    if kind == "x11" or xwayland:
        add(Line("input.xdotool", "input", "Pointer and keyboard (xdotool)", AVAILABLE if which("xdotool")
                 else UNAVAILABLE, "X11" + (": reaches XWayland windows only" if xwayland else ""),
                 "" if which("xdotool") else "sudo apt install xdotool"))
    if wayland:
        status = AVAILABLE if which("ydotool") and _ydotoold(env) else UNAVAILABLE
        add(Line("input.ydotool", "input", "Pointer and keyboard on Wayland (ydotool)", status,
                 "ydotool with its ydotoold daemon" if status == AVAILABLE else "not running here",
                 "" if status == AVAILABLE else "sudo apt install ydotool, then start ydotoold (it can reach every "
                 "window: the gate decides every step)"))
        add(Line("input.portal", "input", "Wayland RemoteDesktop portal", NOT_VERIFIED,
                 "detected only (DESK-15): its use is not built and needs the owner's consent (DESK-D1 / DESK-D2)", ""))
    where = (atspi_where or _atspi_where)()
    add(Line("input.atspi", "input", "Accessible actions and text (AT-SPI: background mode)",
             AVAILABLE if where else UNAVAILABLE, f"through {where}" if where else "no AT-SPI binding",
             "" if where else "sudo apt install gir1.2-atspi-2.0 at-spi2-core python3-gi (the system's Python is "
             "enough; CarlEgid's environment needs nothing)"))

    # ---- targets
    add(Line("targets.atspi", "targets", "Targets from the accessibility tree (DESK-07, first source)",
             AVAILABLE if where else UNAVAILABLE, "roles, labels, states and boxes" if where else "no AT-SPI binding",
             "" if where else "see input.atspi"))
    add(Line("targets.dom", "targets", "Targets from the browser's DOM", NOT_VERIFIED,
             "the browser tools' own path (browser-carlegid extension): not wired to desktop targets yet", ""))
    languages = (tesseract_languages or (lambda: _tesseract_languages(which)))()
    add(Line("targets.ocr", "targets", "Targets read by local OCR (tesseract)", AVAILABLE if languages else UNAVAILABLE,
             f"languages: {', '.join(item for item in languages if item != 'osd')}" if languages else "not installed",
             "" if languages else "sudo apt install tesseract-ocr tesseract-ocr-ita"))
    add(Line("targets.vision", "targets", "Targets by the vision model on crops", NOT_VERIFIED,
             "the fourth source, not wired yet (no model is called by the desktop agent's target selection)", ""))

    # ---- takeover, overlay
    if kind == "x11":
        try:
            has_xi2 = (xinput2 or _xinput2)()
        except Exception:
            has_xi2 = False
        add(Line("input.origin", "safety", "Owner's own input told from the agent's (XInput2)",
                 AVAILABLE if has_xi2 else UNAVAILABLE, "XInput2 devices" if has_xi2 else "no XInput2",
                 "" if has_xi2 else "an X server with the XInput extension"))
    else:
        add(Line("input.origin", "safety", "Owner's own input told from the agent's", UNAVAILABLE,
                 "Wayland gives no program the origin of an input" if wayland else "no graphical session",
                 "a decision of the owner (DESK-D2): direct control stays off here" if wayland else ""))
    if kind == "x11":
        add(Line("overlay", "overlay", "Ink over the apps (click-through window)", NOT_VERIFIED,
                 "X11 allows it; not built yet (DESK-05)", ""))
    elif wayland and _gnome(desktop) and _gnome_overlay(env):
        add(Line("overlay", "overlay", "Ink over the apps (CarlEgid's GNOME Shell extension)", NOT_VERIFIED,
                 "the extension's socket is there (DESK-D1); the owner sees the ink live", ""))
    elif wayland:
        add(Line("overlay", "overlay", "Ink over the apps", UNAVAILABLE, (
            "GNOME has no click-through layer for other programs" if _gnome(desktop) else
            "not verified on this compositor"), "CarlEgid's GNOME Shell extension (DESK-D1): python "
            "scripts/install/install_gnome_overlay.py, then log out and in; meanwhile the ink inside the CarlEgid "
            "interface" if _gnome(desktop) else "DESK-LIVE-OS"))

    # ---- voice
    microphones = _capture_devices()
    add(Line("voice.microphone", "voice", "Microphones", AVAILABLE if microphones else UNAVAILABLE,
             f"{microphones} capture devices listed by the kernel (none opened)",
             "" if microphones else "connect a microphone; the demo needs none"))
    stt = _installed("faster_whisper")
    add(Line("voice.stt", "voice", "Local speech to text (faster-whisper)", AVAILABLE if stt else UNAVAILABLE,
             str(getattr(getattr(settings, "speech", None), "stt_model", "") or "") or "installed" if stt else
             "not installed", "" if stt else "the voice requirements (requirements/) of CarlEgid"))
    vosk_model = Path(os.path.expanduser(str(getattr(getattr(settings, "speech", None), "wake_word_model", "") or "")))
    vosk = _installed("vosk") and vosk_model.is_dir() and str(vosk_model) not in ("", ".")
    add(Line("voice.stop_word", "voice", "Local stop word (Vosk, offline)", AVAILABLE if vosk else UNAVAILABLE,
             str(vosk_model) if vosk else "Vosk or its small model is missing",
             "" if vosk else "pip install vosk and the small model folder named by speech.wake_word_model"))

    # ---- models and hardware
    ollama = getattr(settings, "ollama", None)
    main_model = str(getattr(ollama, "default_model", "") or "")
    vision = str(getattr(ollama, "vision_model", "") or "")
    add(Line("models.roles", "models", "Models for the roles", AVAILABLE if main_model else UNAVAILABLE,
             f"plan and decide: rules + {main_model or '(none)'}; targets: AT-SPI / OCR / {vision or '(no vision)'}; "
             "no model is loaded or called by this check", "" if main_model else "ollama.default_model"))
    gpu = Path("/proc/driver/nvidia/version").exists()
    add(Line("hardware", "hardware", "Hardware", AVAILABLE, f"{os.cpu_count()} CPUs, {_memory_gb()} GB RAM, "
             f"{'an NVIDIA GPU' if gpu else 'no NVIDIA GPU'} (the desktop agent's rules need no GPU)", ""))

    # ---- the modes and the switches
    from engine.tools.desktop import modes

    add(Line("mode.guide", "modes", modes.LABELS[modes.GUIDE], AVAILABLE, "everywhere", ""))
    add(Line("mode.simulation", "modes", modes.LABELS[modes.SIMULATION], AVAILABLE, "everywhere", ""))
    background = "needs AT-SPI" if not where else modes.background_refusal(env)
    add(Line("mode.background", "modes", modes.LABELS[modes.BACKGROUND], UNAVAILABLE if background else AVAILABLE,
             background or "AT-SPI element actions and text",
             "" if not background else "see input.atspi" if not where else "see the platform lines"))
    direct = modes.direct_refusal(section, env, xinput2) if section is not None else \
        "direct control is off (desktop_agent.direct_control)"
    add(Line("mode.direct", "modes", modes.LABELS[modes.DIRECT],
             AVAILABLE if not direct else (OFF if "is off" in direct else UNAVAILABLE), direct or "X11 with XInput2",
             "set desktop_agent.direct_control: true" if "is off" in direct else ""))
    for switch, title in (("enabled", "The desktop agent (the chat's Desktop chip)"),
                          ("gate_existing_tools", "Today's desktop tools through the gate")):
        on = bool(getattr(section, switch, False))
        add(Line(f"switch.{switch}", "switches", title, AVAILABLE if on else OFF, f"desktop_agent.{switch}: {on}",
                 "" if on else f"set desktop_agent.{switch}: true in the settings"))
    if other_wayland:
        add(Line("platform", "system", "This Wayland compositor", NOT_VERIFIED, desktop or "unknown",
                 "DESK-LIVE-OS: KDE (KWin) and wlroots need a real check"))
    lines.extend(platform_lines(env))
    return lines


PLATFORM_STATUS = {"real": AVAILABLE, "simulated": AVAILABLE, "absent": UNAVAILABLE, "not_verified": NOT_VERIFIED}


def platform_lines(env: Mapping[str, str]) -> list[Line]:
    """This desktop's capability matrix (DESK-15, platforms/), one line per capability: what the modes are offered
    from. Real or simulated (a fake desktop) is "available", absent "unavailable", not verified stays "not_verified"."""
    from engine.tools.desktop.platforms import choose
    from engine.tools.desktop.platforms.matrix import STATE_WORDS

    matrix = choose.current(env)
    return [Line(f"platform.{item.id}", "platform", f"{matrix.label}: {item.title}", PLATFORM_STATUS[item.state],
                 f"{STATE_WORDS[item.state]}: {item.detail}" if item.detail else STATE_WORDS[item.state], item.fix)
            for item in matrix.capabilities]


def _atspi_where() -> str:
    from engine.tools.desktop import targets

    return targets.ReaderClient().where()


def _xinput2() -> bool:
    from engine.tools.desktop import x11

    return x11.xinput2()


def doctor(settings=None, env: Mapping[str, str] | None = None, **probes) -> dict:
    """The report: the session, every line, counts per status, and the demo that needs nothing."""
    env = os.environ if env is None else env
    lines = inventory(settings, env, **probes)
    counts = {status: sum(line.status == status for line in lines) for status in SYMBOLS}
    kind, desktop = session_kind(env)
    return {"system": platform.system(), "session": kind, "desktop": desktop, "lines": [asdict(line) for line in lines],
            "counts": counts, "demo": DEMO,
            "note": "Read only: nothing was started, captured or installed, and no model was called."}


def render(report: dict) -> str:
    out = [f"Desktop agent on {report['system']} ({report['session']}{', ' + report['desktop'] if report['desktop'] else ''})"]
    for line in report["lines"]:
        out.append(f"{SYMBOLS.get(line['status'], '?')} {line['title']}: {line['detail']}")
        if line["fix"]:
            out.append(f"    -> {line['fix']}")
    out.append(f"A demo that needs no microphone, capture or network: {report['demo']}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="The desktop agent's capabilities on this computer (read only).")
    parser.add_argument("--json", action="store_true")
    options = parser.parse_args(argv)
    try:
        from engine.core.settings import get_settings

        settings = get_settings()
    except Exception:                                  # a broken settings file: the platform lines still print
        settings = None
    report = doctor(settings)
    print(json.dumps(report, indent=1, ensure_ascii=False) if options.json else render(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
