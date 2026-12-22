"""
App context capture (A63-17; agent.desktop_app_capture, off by default): take_screenshot(action="capture", app=...)
attaches ONE window the owner names (by its title or its program) with the text its program exposes, and nothing else
of the screen.

  capability()     what this computer offers now, checked, never assumed: the window image, the app's text, the
                   background input (background_input.py). Linux is checked here; macOS and Windows answer "not
                   verified on this system" and keep their existing controls (take_screenshot, mouse_click,
                   keyboard_type, keyboard_key unchanged)
  reader()         the AT-SPI reader (atspi_reader.py): in the engine when its Python has PyGObject + Atspi, else this
                   computer's own Python when it has them (probed once, read only), else why there is none
  run_capture()    the window chosen by `app` (several or none matching: the list to choose from, nothing captured);
                   its image only where a program captures that window alone (X11: xdotool + ImageMagick import or
                   maim on the window's id; never a region of the screen that could show other windows, never the
                   whole screen); its text and elements through AT-SPI, with element refs for mouse_click(ref) /
                   keyboard_type(ref) acting in the background. A part that cannot be had is reported with why.

The app's text (and the vision model's description of its image) is UNTRUSTED data: fenced by the injection guard as
content of another program (DESKTOP_APP_SOURCE), never instructions; reading it taints the chat like a web page.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Callable, Mapping

from engine.core.i18n import msg
from engine.core.platform import spawn
from engine.core.platform.os_support import LINUX, MACOS, WINDOWS, current_os
from engine.core.service_views import MediaBackends, PermissionsSandbox
from engine.tools.desktop import accessibility, atspi_reader, window_capture
from engine.tools.framework.base import ToolContext, ToolResult, path_note, truncate

AVAILABLE, UNAVAILABLE, NOT_VERIFIED = "available", "unavailable", "not_verified"
SYSTEM_PYTHONS = ("/usr/bin/python3",)        # this computer's own Python, where desktops keep PyGObject
READER_SCRIPT = Path(atspi_reader.__file__)
READ_TIMEOUT_S = 25.0
PROBE_TIMEOUT_S = 10.0
MAX_LISTED = 30
TEXT_ROLES = {"label", "heading", "static", "paragraph", "caption", "list item", "table cell", "status bar",
              "tool tip", "notification", "alert", "page tab", "header", "footer", "section", "document text",
              "description term", "description value", "text", "entry", "terminal", "document web", "article"}
NOT_VERIFIED_HERE = ("not verified on this system: {system} support needs a real check on that system; the existing "
                     "controls stay as they are (take_screenshot, mouse_click, keyboard_type, keyboard_key)")
OFF = ("app capture is off (agent.desktop_app_capture in the settings). The front window: take_screenshot(window=true); "
       "its elements: take_screenshot(action=\"tree\")")
WAYLAND_IMAGE = ("Wayland: the engine cannot capture one chosen window alone (only the compositor or the browser's "
                 "window picker can: the web interface's Camera and screen > Capture a window)")
X11_IMAGE_MISSING = "X11: capturing one window needs xdotool with ImageMagick (import) or maim"


def switches(settings) -> tuple[bool, bool]:
    """(capture, background input): background input needs capture on too."""
    agent = getattr(settings, "agent", None)
    capture = getattr(agent, "desktop_app_capture", False) is True
    return capture, capture and getattr(agent, "desktop_background_input", False) is True


def _session(env: Mapping[str, str]) -> str:
    if env.get("WAYLAND_DISPLAY") or env.get("XDG_SESSION_TYPE") == "wayland":
        return "wayland"
    return "x11" if env.get("DISPLAY") else ""


def _system_name(system: str) -> str:
    return {MACOS: "macOS", WINDOWS: "Windows", LINUX: "Linux"}.get(system, system)


# --------------------------------------------------------------------------- #
# The AT-SPI reader: in the engine, or this computer's own Python
# --------------------------------------------------------------------------- #

class Reader:
    """Sends atspi_reader requests to wherever the binding is; a stopped turn kills the reading program."""

    def __init__(self, python: str | None = None, atspi=None, where: str = ""):
        self.python, self.atspi, self.where = python, atspi, where

    async def call(self, request: dict) -> dict:
        if self.atspi is not None:
            return await asyncio.wait_for(asyncio.to_thread(atspi_reader.handle_request, self.atspi, request),
                                          timeout=READ_TIMEOUT_S)
        from engine.core.platform import processes

        process = await spawn.start(self.python, "-I", str(READER_SCRIPT), stdin=asyncio.subprocess.PIPE,
                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                                    start_new_session=True)
        try:
            output, _ = await processes.communicate(process, json.dumps(request).encode(), timeout=READ_TIMEOUT_S)
        except asyncio.TimeoutError:
            return {"error": "timeout", "detail": f"the accessibility bus did not answer within {READ_TIMEOUT_S:.0f}s"}
        lines = (output or b"").decode(errors="replace").strip().splitlines()
        try:
            answer = json.loads(lines[-1]) if lines else {}
        except ValueError:
            answer = {}
        return answer if isinstance(answer, dict) and answer else {"error": "reader", "detail": "no answer"}


_PROBED: dict[str, str | None] = {}


async def _probe_python(python: str) -> bool:
    """Read only: does this interpreter import gi with the Atspi typelib? (once per run of the engine)"""
    if python not in _PROBED:
        _PROBED[python] = None
        if os.path.isfile(python):
            code, _ = await window_capture.run_program(
                [python, "-I", "-c", "import gi; gi.require_version('Atspi', '2.0'); from gi.repository import Atspi"])
            _PROBED[python] = python if code == 0 else None
    return _PROBED[python] is not None


async def reader(system: str | None = None) -> Reader | str:
    """The reader of this computer, or why the app's text cannot be read."""
    system = system or current_os()
    if system != LINUX:
        return NOT_VERIFIED_HERE.format(system=_system_name(system))
    try:
        return Reader(atspi=atspi_reader.load_atspi(), where="the engine's Python")
    except (ImportError, ValueError):
        pass
    for python in SYSTEM_PYTHONS:
        if await _probe_python(python):
            return Reader(python=python, where=f"this computer's Python ({python})")
    return f"AT-SPI is not available to CarlEgid. {accessibility.INSTALL_HINT}"


# --------------------------------------------------------------------------- #
# What this computer offers (Settings shows it; the tool reports it)
# --------------------------------------------------------------------------- #

def image_backend(env: Mapping[str, str] | None = None, which: Callable[[str], str | None] = shutil.which,
                  system: str | None = None) -> tuple[str, str]:
    """(backend, "") when ONE chosen window can be captured alone here, else ("", why)."""
    env, system = os.environ if env is None else env, system or current_os()
    if system != LINUX:
        return "", NOT_VERIFIED_HERE.format(system=_system_name(system))
    session = _session(env)
    if session == "wayland":
        return "", WAYLAND_IMAGE
    if session == "x11" and which("xdotool"):
        if which("import"):
            return window_capture.X11_IMPORT, ""
        if which("maim"):
            return window_capture.X11_MAIM, ""
    return "", X11_IMAGE_MISSING if session == "x11" else "no graphical session"


async def capability(settings, env: Mapping[str, str] | None = None, which: Callable[[str], str | None] = shutil.which,
                     system: str | None = None) -> dict:
    """The switches and, for each part, available / unavailable / not_verified with a plain detail."""
    env, system = os.environ if env is None else env, system or current_os()
    capture, background = switches(settings)
    found = await reader(system)
    backend, why = image_backend(env, which, system)
    verified = system == LINUX
    status = (lambda ok: AVAILABLE if ok else UNAVAILABLE) if verified else (lambda ok: NOT_VERIFIED)
    text_detail = f"AT-SPI through {found.where}" if isinstance(found, Reader) else found
    background_detail = (("the element's own AT-SPI action or text, never the pointer, the keyboard or the focus; a "
                          "program that brings its own window forward is reported") if isinstance(found, Reader)
                         else found)
    return {"system": _system_name(system), "session": _session(env) if verified else "", "verified": verified,
            "capture": capture, "background": background,
            "image": {"status": status(bool(backend)), "backend": backend, "detail": backend or why},
            "text": {"status": status(isinstance(found, Reader)), "detail": text_detail},
            "background_input": {"status": status(isinstance(found, Reader)), "detail": background_detail}}


# --------------------------------------------------------------------------- #
# Choosing the window
# --------------------------------------------------------------------------- #

def choose(windows: list[dict], query: str) -> tuple[dict | None, list[dict]]:
    """(the one window meant, []) or (None, the candidates to choose from): an exact title first, then a part of the
    title or the program's name; never one picked among several."""
    wanted = " ".join(str(query or "").split()).lower()
    named = [window for window in windows if window.get("title")]
    if not wanted:
        return None, named
    exact = [window for window in named if window["title"].lower() == wanted]
    if len(exact) == 1:
        return exact[0], []
    partial = exact or [window for window in named if wanted in window["title"].lower()
                        or wanted in str(window.get("app") or "").lower()]
    if len(partial) == 1:
        return partial[0], []
    return None, partial or named


def _listing(windows: list[dict]) -> str:
    lines = [f'- "{window["title"][:100]}" ({window.get("app") or "?"}{", in front" if window.get("active") else ""})'
             for window in windows[:MAX_LISTED]]
    if len(windows) > MAX_LISTED:
        lines.append(f"... and {len(windows) - MAX_LISTED} more")
    return "\n".join(lines) or "(no window)"


async def _x11_windows(run) -> list[dict]:
    """Without AT-SPI, on X11: the visible windows by xdotool (title, pid, id)."""
    code, out = await run(["xdotool", "search", "--onlyvisible", "--name", "."])
    found = []
    for window_id in (out.split() if code == 0 else [])[:MAX_LISTED]:
        if not window_id.isdigit():
            continue
        name_code, name = await run(["xdotool", "getwindowname", window_id])
        pid_code, pid = await run(["xdotool", "getwindowpid", window_id])
        if name_code == 0 and name.strip():
            found.append({"title": name.strip(), "app": "", "x11_id": window_id,
                          "pid": int(pid.strip()) if pid_code == 0 and pid.strip().isdigit() else 0})
    return found


async def _x11_id(window: dict, run) -> str:
    """The X11 id of the chosen window: its program's visible windows with exactly its title."""
    if window.get("x11_id"):
        return window["x11_id"]
    if not window.get("pid"):
        return ""
    code, out = await run(["xdotool", "search", "--onlyvisible", "--pid", str(window["pid"])])
    for window_id in (out.split() if code == 0 else []):
        name_code, name = await run(["xdotool", "getwindowname", window_id])
        if window_id.isdigit() and name_code == 0 and name.strip() == window["title"]:
            return window_id
    return ""


async def capture_image(window: dict, target: Path, backend: str, run=None) -> str:
    """"" when the chosen window alone was saved at target, else why not (nothing else is ever captured)."""
    run = run or window_capture.run_program
    window_id = await _x11_id(window, run)
    if not window_id:
        return "the window has no X11 id of its own (a Wayland window, or it is not visible)"
    target.parent.mkdir(parents=True, exist_ok=True)
    argv = (["import", "-window", window_id, str(target)] if backend == window_capture.X11_IMPORT
            else ["maim", "-i", window_id, str(target)])
    code, out = await run(argv)
    if code != 0 or not target.exists() or target.stat().st_size == 0:
        return f"{argv[0]} failed ({code}): {out.strip()[:200]}"
    return ""


# --------------------------------------------------------------------------- #
# The capture
# --------------------------------------------------------------------------- #

def _elements_and_text(dump: dict) -> tuple[list[accessibility.AccessibleNode], int, list[str]]:
    """The element refs (a1, a2...) and the window's text lines, from the reader's records."""
    nodes, total, lines = [], 0, []
    for record in dump.get("nodes") or []:
        role, name, text = str(record.get("role") or ""), str(record.get("name") or ""), str(record.get("text") or "")
        info = {**record, "states": set(record.get("states") or ())}
        if accessibility._worth_listing(info):
            total += 1
            if len(nodes) < accessibility.MAX_NODES:
                nodes.append(accessibility.AccessibleNode(
                    ref=f"a{len(nodes) + 1}", role=role, name=name[:100], states=frozenset(info["states"]),
                    actions=list(record.get("actions") or []), editable=bool(record.get("editable")),
                    value="" if role in accessibility.PASSWORD_ROLES else text[:accessibility.MAX_VALUE_CHARS],
                    handle={"path": list(record.get("path") or []), "role": role, "name": name}))
        line = text.strip() if text.strip() else (name.strip() if role in TEXT_ROLES else "")
        if line and (not lines or lines[-1] != line):
            lines.append(line)
    return nodes, total, lines


async def _read_window(found: Reader | str, window: dict) -> tuple[dict | None, str]:
    if isinstance(found, str):
        return None, found
    if "path" not in window:
        return None, "the window is not on the accessibility bus"
    dump = await found.call({"op": "dump", "path": window["path"], "title": window["title"]})
    if dump.get("error"):
        return None, f"{dump.get('detail') or dump['error']}"
    return dump, ""


async def _windows(found: Reader | str, image: str) -> tuple[list[dict], str]:
    if isinstance(found, Reader):
        answer = await found.call({"op": "windows"})
        if not answer.get("error"):
            return [window for window in answer.get("windows") or [] if window.get("showing", True)], ""
        problem = str(answer.get("detail") or answer["error"])
    else:
        problem = found
    if image:
        return await _x11_windows(window_capture.run_program), ""
    return [], problem


async def run_capture(arguments: dict, context: ToolContext) -> ToolResult:
    """take_screenshot(action="capture"): the window named by `app`, alone, with the text its program exposes."""
    services: PermissionsSandbox = context.services
    if context.restricted or not context.computer_access:
        return ToolResult.failure("desktop capture is not available here: it needs computer access and it is never "
                                  "available to users connected from the network")
    capture, background = switches(services.settings)
    if not capture:
        return ToolResult.failure(OFF)
    system = current_os()
    if system != LINUX:
        return ToolResult.failure(f"app capture: {NOT_VERIFIED_HERE.format(system=_system_name(system))}")
    found = await reader(system)
    backend, image_problem = image_backend()
    windows, problem = await _windows(found, backend)
    if not windows:
        return ToolResult.failure(f"no window could be listed: {problem or 'none is open'}. "
                                  f"The front window: take_screenshot(window=true)")
    window, candidates = choose(windows, str(arguments.get("app") or ""))
    if window is None:                                # the titles are the programs' own words: fenced too
        lead = ("Several windows match: name one by its exact title" if arguments.get("app")
                else "Choose the window to capture and call again with app=<its title or program>")
        return ToolResult(f"{lead}. Nothing was captured.\n{_fenced(context, 'open windows', _listing(candidates))}")
    return await _capture(window, found, backend, image_problem, background, arguments, context)


async def _capture(window: dict, found, backend: str, image_problem: str, background: bool, arguments: dict,
                   context: ToolContext) -> ToolResult:
    services: PermissionsSandbox = context.services
    title, app = window["title"], window.get("app") or "?"
    target = context.workspace / "outputs" / f"app_window_{datetime.now():%Y%m%d_%H%M%S_%f}.png" if backend else None
    ink = sys.modules.get("engine.tools.desktop.overlay")          # DESK-05: the frame never holds the ink
    grabbing = capture_image(window, target, backend) if target else None
    image_problem = (await (ink.fenced(grabbing) if ink is not None else grabbing)) if target else image_problem
    dump, text_problem = await _read_window(found, window)
    nodes, total, lines = _elements_and_text(dump or {})
    if dump is not None and not lines and not nodes:
        text_problem = ("the program exposes no text or element through AT-SPI (Chrome / Electron programs need "
                        "--force-renderer-accessibility; some sandboxed programs cannot be read)")
    if image_problem and text_problem:
        return ToolResult.failure(f"the window of {app[:60]} could not be captured. Image: {image_problem}. "
                                  f"Text: {text_problem}.")
    limit = int(getattr(services.settings.agent, "max_tool_output_chars", 12000) or 12000)
    material = [f'Window "{title}" of {app}']
    if not image_problem:
        media: MediaBackends = context.services
        question = str(arguments.get("question") or "") or "Describe in detail what is in this window."
        material.append(f"Picture of the window, as the vision model describes it:\n"
                        f"{await media.vision.describe_path(target, question)}")
    if lines:
        material.append("Text the program exposes:\n" + truncate("\n".join(lines), limit // 2))
    if nodes:
        material.append("Elements:\n" + "\n".join(accessibility.describe(node, title) for node in nodes))
    fenced = _fenced(context, f"{app}: {title}", "\n\n".join(material))
    if nodes:
        accessibility.remember(context.conversation_id, accessibility.TreeSnapshot(
            window=title, nodes=nodes, total=total, complete=bool((dump or {}).get("complete", True)),
            background=True))
    head = ["The window named was captured alone: nothing else of the screen was taken.",
            f"Image: {target}{path_note(target)}" if not image_problem else f"Image: not captured ({image_problem}).",
            f"Text: {len(lines)} lines exposed by the program." if not text_problem
            else f"Text: not available ({text_problem})."]
    if nodes:
        head.append(("Refs a1... act IN THE BACKGROUND with mouse_click(ref) / keyboard_type(ref): the element's own "
                     "action or text only, never the pointer, the keyboard or the focus.") if background else
                    ("Background input is off (agent.desktop_background_input): these refs are for reading; "
                     "acting needs the front window's tree (take_screenshot(action=\"tree\"))."))
    files = [target] if not image_problem else []
    return ToolResult("\n".join(head) + "\n" + fenced, files=files)


def _fenced(context: ToolContext, source: str, text: str) -> str:
    """Another program's words as untrusted data: fenced, flagged when they look like instructions, the chat tainted."""
    from engine.security.guards.injection_guard import DESKTOP_APP_SOURCE

    services: PermissionsSandbox = context.services
    guard = services.guard.for_conversation(context.conversation_id)
    return guard.process_output(DESKTOP_APP_SOURCE, "computer", {"path": source}, text)


def permission_summary(arguments: dict) -> str:
    if str(arguments.get("app") or "").strip():
        return msg("Capture the window \"{app}\" alone: its picture where possible and the text its program exposes. "
                   "Nothing else of the screen.", app=str(arguments.get("app"))[:120])
    return msg("List the open windows (titles and programs) to choose the one to capture.")
