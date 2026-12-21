"""
What the desktop agent may see, and what never leaves (DESK-PRIV). Imported by a desktop session only, never at
start-up.

  CaptureScope      what the owner chose to show: ONE window (by its X11 id / title / pid), a region, or a monitor
  PrivateCapture    a frame only while the session is alive and its capture authorised, only of the chosen scope,
                    cropped to it BEFORE anything else sees it (OCR, inference, an upload): the grab itself is given
                    the box, never the desktop. A window that vanished, was covered by an excluded app, or a revoked
                    permission ends the capture with an error: it never widens to the whole desktop. Password / PIN /
                    one-time-code / card fields (AT-SPI "password text", input type=password, the label rules of
                    engine/integrations/browser/safety.py) are blacked out in every frame; where a secret field is
                    known to be there but cannot be placed, no frame is produced at all
  EXCLUDED_APPS     programs never captured (password managers, keyrings, banking): the owner can add more
  never read        the clipboard, notifications, logs and recordings: nothing here (or in the desktop agent) reads
                    them; there is no general keystroke recording (x11.EscapeWatcher compares only the Escape key)
  temporary chats   frames live in memory only: persist() refuses to write one for a temporary chat
  classify()        local voice / local model / fully offline, shown to the owner for each session
  EgressGuard       nothing leaves without the owner's explicit grant for that destination; a fully offline session
                    sends nothing at all; the WEB button's red state (engine/core/platform/net_block.py) refuses
                    everything and every refused attempt is recorded where the WEB button shows it (net_attempts.py)
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

EXCLUDED_APPS = ("keepassxc", "keepass", "bitwarden", "1password", "enpass", "lastpass", "dashlane", "protonpass",
                 "proton pass", "seahorse", "gnome-keyring", "kwalletmanager", "kwallet", "passwordsafe",
                 "password safe", "authenticator", "authy", "yubico", "home banking", "homebanking", "banking",
                 "banca", "bank", "paypal", "wallet")
LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost"}
FULLY_OFFLINE, LOCAL_MODEL, LOCAL_VOICE, CLOUD = "fully_offline", "local_model", "local_voice", "cloud"
CLIPBOARD_READERS = ("xclip", "xsel", "wl-paste", "pyperclip", "get_clipboard", "Gtk.Clipboard", "QClipboard",
                     "Get-Clipboard", "pbpaste", "dbus-monitor", "org.freedesktop.Notifications")


class CaptureRefused(Exception):
    """No frame: outside an authorised session, the scope gone or excluded, or a secret field that cannot be masked."""


class SecretUnplaced(Exception):
    """A secret field is in the scope but its position is not known: no frame may be sent."""


@dataclass(frozen=True)
class Box:
    x: int
    y: int
    width: int
    height: int

    def intersect(self, other: "Box") -> "Box | None":
        left, top = max(self.x, other.x), max(self.y, other.y)
        right = min(self.x + self.width, other.x + other.width)
        bottom = min(self.y + self.height, other.y + other.height)
        return Box(left, top, right - left, bottom - top) if right > left and bottom > top else None


@dataclass(frozen=True)
class CaptureScope:
    kind: str                              # window | region | monitor
    window: int | None = None              # X11 window id (window scope)
    title: str = ""
    pid: int | None = None
    region: Box | None = None
    monitor: int | None = None
    monitor_name: str = ""                 # monitor scope: followed by name (an unplug never shifts it to another)


@dataclass(frozen=True)
class Located:
    """Where the scope is now: its box on the screen, the app it shows, and whether it is covered by another window."""
    box: Box
    app: str = ""
    title: str = ""
    covered_by: tuple[str, ...] = ()       # the apps of windows overlapping it, above it


@dataclass
class Frame:
    image: object                          # PIL image (or anything the grab returned) of the scope only
    box: Box
    version: int
    masked: int = 0                        # secret fields blacked out


def excluded(app: str, title: str = "", extra: tuple[str, ...] = ()) -> str:
    """The exclusion that matches this program or window ("" = none)."""
    words = f"{app} {title}".lower()
    for name in EXCLUDED_APPS + tuple(item.lower() for item in extra):
        if re.search(rf"(?<![^\W_]){re.escape(name)}(?![^\W_])", words):
            return name
    return ""


def black_out(image, rects: list[Box], origin: Box, scale: float = 1.0):
    """Fills each rectangle (screen coordinates) inside the frame with black; returns how many were drawn. `scale`:
    image pixels per screen unit (a HiDPI stream); the edges are rounded outwards, so a mask is never smaller."""
    import math

    from PIL import ImageDraw

    draw = ImageDraw.Draw(image)
    drawn = 0
    for rect in rects:
        inside = rect.intersect(origin)
        if inside is None:
            continue
        left, top = math.floor((inside.x - origin.x) * scale), math.floor((inside.y - origin.y) * scale)
        right = math.ceil((inside.x - origin.x + inside.width) * scale) - 1
        bottom = math.ceil((inside.y - origin.y + inside.height) * scale) - 1
        draw.rectangle([left, top, right, bottom], fill=(0, 0, 0))
        drawn += 1
    return drawn


class PrivateCapture:
    """locate(scope) -> Located | None; grab(box) -> image of exactly that box; secrets(box) -> list[Box] (raises
    SecretUnplaced when a secret field is there but cannot be placed); alive() -> the session may capture now."""

    def __init__(self, scope: CaptureScope, *, alive: Callable[[], bool], locate: Callable[[CaptureScope], Located | None],
                 grab: Callable[[Box], object], secrets: Callable[[Box], list[Box]],
                 excluded_apps: tuple[str, ...] = (), screen: Box | None = None):
        self.scope, self.alive, self.locate, self.grab, self.secrets = scope, alive, locate, grab, secrets
        self.excluded_apps = excluded_apps
        self.screen = screen
        self.version = 0
        self.authorised = True

    def revoke(self) -> None:
        self.authorised = False

    def prepare(self) -> tuple[Box, list[Box]]:
        """(the box to grab now, the secret fields to black out in it): CaptureRefused when no frame may be taken."""
        if not self.authorised:
            raise CaptureRefused("the capture permission was revoked")
        if not self.alive():
            raise CaptureRefused("no authorised desktop session")
        if self.scope.kind == "region" and self.scope.region is not None:
            located = Located(self.scope.region)
        else:
            located = self.locate(self.scope)
        if located is None:
            raise CaptureRefused("the chosen window is gone: the capture ends (it never widens to the desktop)")
        hit = excluded(located.app, located.title, self.excluded_apps)
        if hit:
            raise CaptureRefused(f"{located.app or located.title} is never captured ({hit})")
        for app in located.covered_by:
            if excluded(app, "", self.excluded_apps):
                raise CaptureRefused("a private program covers the chosen window: no frame")
        box = located.box if self.screen is None else located.box.intersect(self.screen)
        if box is None or box.width <= 0 or box.height <= 0:
            raise CaptureRefused("the chosen scope is off the screen")
        try:
            rects = self.secrets(box)
        except SecretUnplaced as exc:
            raise CaptureRefused(f"a secret field cannot be masked: no frame ({exc})") from exc
        return box, rects

    def finish(self, image, box: Box, rects: list[Box], scale: float = 1.0) -> Frame:
        """The grabbed image of `box` with every secret field blacked out, as the next versioned frame."""
        masked = black_out(image, rects, box, scale) if rects else 0
        self.version += 1
        return Frame(image=image, box=box, version=self.version, masked=masked)

    def frame(self) -> Frame:
        box, rects = self.prepare()
        image = self.grab(box)                       # cropped at the source: nothing outside the box is ever read
        return self.finish(image, box, rects)


def secret_boxes(nodes) -> list[Box]:
    """The boxes of the secret fields among accessibility nodes (role password text, or a label that asks for a
    password, a one-time code, a PIN or card data); SecretUnplaced when one has no position."""
    from engine.integrations.browser.safety import CARD_HINTS, OTP_HINTS, PASSWORD_HINTS

    boxes = []
    for node in nodes:
        role, name = getattr(node, "role", ""), getattr(node, "name", "") or ""
        secret = role == "password text" or bool(getattr(node, "secret", False)) or (
            role in ("text", "entry", "password text", "spin button")
            and any(pattern.search(name) for pattern in (PASSWORD_HINTS, OTP_HINTS, CARD_HINTS)))
        if not secret:
            continue
        bounds = getattr(node, "bounds", None)
        if not bounds or bounds[2] <= 0 or bounds[3] <= 0:
            raise SecretUnplaced(f"{role} \"{name[:40]}\" has no position")
        boxes.append(Box(*bounds))
    return boxes


def persist(frame: Frame, path: Path, *, temporary: bool) -> Path:
    """A frame written to disk (a session's evidence): never for a temporary chat."""
    if temporary:
        raise CaptureRefused("a temporary chat keeps no frame")
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.image.save(path)
    path.chmod(0o600)
    return path


# --------------------------------------------------------------------------- #
# What leaves this computer
# --------------------------------------------------------------------------- #

def _local(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return host in LOCAL_HOSTS


def classify(*, voice_local: bool, model_endpoints: tuple[str, ...], other_endpoints: tuple[str, ...] = ()) -> str:
    """The session's class, shown to the owner: fully offline (nothing it uses is off this computer), local model,
    local voice (the voice stays here, the model does not), or cloud."""
    model_local = all(_local(url) for url in model_endpoints)
    others_local = all(_local(url) for url in other_endpoints)
    if voice_local and model_local and others_local:
        return FULLY_OFFLINE
    if model_local:
        return LOCAL_MODEL
    if voice_local:
        return LOCAL_VOICE
    return CLOUD


@dataclass
class EgressGuard:
    """Every send of a desktop session passes here. allowed() is the decision; send() refuses or calls the sender."""

    classification: str
    granted: set[str] = field(default_factory=set)      # destinations (scheme://host:port) the owner granted
    user_id: str | None = None
    refused: list[dict] = field(default_factory=list)   # what was stopped, for the session's journal

    @staticmethod
    def destination(url: str) -> str:
        parts = urlsplit(url)
        return f"{parts.scheme}://{parts.hostname}:{parts.port or (443 if parts.scheme == 'https' else 80)}"

    def allowed(self, url: str) -> str:
        """"" = may send; else why not."""
        from engine.core.platform import net_block

        if self.classification == FULLY_OFFLINE:
            return "this desktop session is fully offline: nothing leaves this computer"
        if net_block.blocked_for(self.user_id) and not _local(url):
            return "the WEB button is red: nothing leaves this computer"
        if self.destination(url) not in self.granted:
            return "the owner has not granted this destination for the desktop session"
        return ""

    def send(self, url: str, data: bytes, sender: Callable[[str, bytes], object]):
        reason = self.allowed(url)
        if reason:
            from engine.core.platform import net_attempts

            parts = urlsplit(url)
            net_attempts.record("send", user=self.user_id, host=parts.hostname or "", port=parts.port, url=url,
                                data=f"{len(data)} bytes of a desktop session", tool="desktop_agent",
                                detail=reason, stopped="refused by the desktop agent's egress guard")
            self.refused.append({"destination": self.destination(url), "bytes": len(data), "reason": reason})
            raise CaptureRefused(reason)
        return sender(url, data)
