"""
The single permission gate of the desktop agent (DESK-GATE): every desktop action, whatever its path (an accessible
element's ref, pixel coordinates, typing, keys, a drag), passes through decide() before its input is sent. The
decision is DETERMINISTIC (the role, the labels, the keys, the window and app rules); the model may only ADD a risk
flag, it never lowers a verdict and never takes the final decision.

  allow     runs (the tool's own policy is "auto")
  ask       the tool's ordinary permission (full access and "always allow" may apply)
  confirm   the explicit confirmation by the local owner, every time: full access does not apply, no automation,
            MCP client, delegated agent or remote user can give it (DESK-CONFIRM shows it)
  refuse    never sent

Built on the policies of accessible_actions.py (send / submit / buy / pay / book / delete / log in / save always
confirmed: the browser agent's multilingual words, engine/integrations/browser/safety.py) and extended with: Enter /
Return / ctrl+Enter in a field that submits (or whose kind is unknown), typing into a password / PIN / one-time code
/ card / IBAN field or typing such a value, a newline typed into a single-line field, Delete outside a text field and
shift+Delete anywhere (they delete the selected item: DESK-09), closing windows, quitting apps, granting access, sharing or disclosing data, system shortcuts (lock, log out, force quit, switching console: never
sent; run dialogs: confirm), and CarlEgid's own interface (its windows and its confirmation cards are never a
target: refused). A target that cannot be identified is treated as sensitive.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

from engine.integrations.browser.safety import (
    CARD_HINTS, IBAN_HINTS, OTP_HINTS, PASSWORD_HINTS, SENSITIVE_PAGE, commit_words, sensitive_text,
)

ALLOW, ASK, CONFIRM, REFUSE = "allow", "ask", "confirm", "refuse"
SEVERITY = {ALLOW: 0, ASK: 1, CONFIRM: 2, REFUSE: 3}
KINDS = ("click", "double_click", "right_click", "middle_click", "type", "key", "drag", "scroll", "hover",
         "close_window", "quit_app", "focus_window", "open_app",
         # DESK-08's action set; point / wait / read send no input (DESK-04's guide shows a point)
         "move_window", "resize_window", "minimise_window", "open_url", "open_folder", "open_file", "mail_draft",
         "point", "wait", "read")
BUTTON_ROLES = {"push button", "button", "toggle button", "menu item", "link", "check menu item", "radio menu item"}
SECRET_ROLES = {"password text"}
SINGLE_LINE_ROLES = {"entry", "text", "spin button", "combo box", "search", "password text", "editbar"}
MULTILINE_ROLES = {"paragraph", "document text", "terminal", "document frame"}

# --------------------------------------------------------------------------- #
# Words and keys
# --------------------------------------------------------------------------- #

def _words(*items: str) -> re.Pattern:
    return re.compile("|".join(rf"(?<![^\W_]){re.escape(item).replace(chr(92) + ' ', r'[\s_-]*')}(?![^\W_])"
                               for item in items), re.IGNORECASE)


CLOSE_WORDS = _words("close", "close window", "close tab", "quit", "exit", "chiudi", "chiudi finestra", "esci",
                     "termina", "fermer", "quitter", "cerrar", "salir", "schließen", "beenden", "fechar", "sair",
                     "закрыть", "выход", "关闭", "退出", "閉じる", "終了")
GRANT_WORDS = _words("allow", "allow access", "grant", "grant access", "give access", "authorize", "authorise",
                     "permit", "trust", "share", "share screen", "disclose", "export", "invite", "make public",
                     "consenti", "concedi", "autorizza", "permetti", "fidati", "condividi", "condividi schermo",
                     "esporta", "invita", "rendi pubblico", "autoriser", "partager", "permitir", "compartir",
                     "erlauben", "zulassen", "freigeben", "teilen", "permitir acesso", "compartilhar")
TRASH_WORDS = _words("trash", "move to trash", "recycle bin", "bin", "wastebasket", "cestino", "sposta nel cestino",
                     "corbeille", "papelera", "papierkorb", "lixeira", "корзина", "回收站", "ゴミ箱")
# Never sent: they lock, end or switch the owner's session, or kill programs blindly
NEVER_KEYS = {"super+l", "ctrl+alt+l", "ctrl+super+l", "ctrl+alt+delete", "ctrl+alt+del", "ctrl+alt+backspace",
              "ctrl+alt+escape", "super+shift+q", "ctrl+alt+shift+delete", "super+shift+e", "alt+sysrq", "xf86logoff",
              "xf86poweroff", "xf86sleep", "xf86screensaver", "ctrl+alt+end", "super+alt+delete"}
NEVER_KEY_PATTERNS = (re.compile(r"^ctrl\+alt\+f\d{1,2}$"), re.compile(r"sysrq"), re.compile(r"^xf86(power|sleep|logoff)"))
RUN_DIALOG_KEYS = {"alt+f2", "super+r"}
CLOSE_KEYS = {"alt+f4", "ctrl+w", "ctrl+q", "ctrl+shift+w", "ctrl+shift+q", "super+q", "cmd+q", "cmd+w", "ctrl+f4"}
ENTER_KEYS = {"return", "enter", "kp_enter"}
DELETE_KEYS = {"delete", "shift+delete", "kp_delete"}       # outside a text field: deletes the selected item (file...)
SUBMIT_COMBOS = {"ctrl+return", "ctrl+enter", "ctrl+kp_enter", "shift+return", "alt+return", "super+return",
                 "cmd+return", "cmd+enter"}
KEY_ALIASES = {"control": "ctrl", "control_l": "ctrl", "control_r": "ctrl", "alt_l": "alt", "alt_r": "alt",
               "shift_l": "shift", "shift_r": "shift", "super_l": "super", "super_r": "super", "meta": "super",
               "win": "super", "esc": "escape", "del": "delete", "kp_enter": "kp_enter"}
MODIFIER_ORDER = ("ctrl", "alt", "shift", "super", "cmd")


def normalise_keys(keys: str) -> str:
    """'Control_L+Alt+Delete' -> 'ctrl+alt+delete' (modifiers in a fixed order, the key last)."""
    parts = [KEY_ALIASES.get(part.strip().lower(), part.strip().lower()) for part in keys.split("+") if part.strip()]
    modifiers = [name for name in MODIFIER_ORDER if name in parts]
    rest = [part for part in parts if part not in MODIFIER_ORDER]
    return "+".join(modifiers + rest)


# --------------------------------------------------------------------------- #
# What an action is
# --------------------------------------------------------------------------- #

@dataclass(frozen=True)
class Target:
    """The element (or the place) an action reaches, as resolved from the latest observation."""

    role: str = ""                        # AT-SPI role, a DOM kind, or "" when unknown (a bare pixel)
    name: str = ""                        # its label now
    description: str = ""                 # tooltip / accessible description
    previous_names: tuple[str, ...] = ()  # labels it had before (a relabelled control keeps its old meaning)
    app: str = ""                         # the program
    window: str = ""                      # the window title
    pid: int | None = None
    secret: bool = False                  # a password / PIN field (AT-SPI password text, input type=password)
    multiline: bool | None = None         # None = unknown
    submits: bool | None = None           # Enter submits it (a single-line field of a form); None = unknown
    source: str = ""                      # ref | pixel | dom | ocr | vision

    def texts(self) -> str:
        return " | ".join(part for part in (self.name, self.description, *self.previous_names) if part)


@dataclass(frozen=True)
class DesktopAction:
    kind: str
    target: Target | None = None
    text: str = ""                        # typed text
    keys: str = ""                        # xdotool syntax: "ctrl+s", "Return"
    destination: Target | None = None     # where a drag drops
    model_flags: tuple[str, ...] = ()     # risks the model ADDED (it can never remove one)


@dataclass(frozen=True)
class GateDecision:
    verdict: str
    risk: str = ""                        # the first reason's code: purchase, delete, send, secret, submit, close...
    reasons: tuple[str, ...] = ()
    full_access_applies: bool = True      # False for confirm / refuse: "always allow" never skips them
    owner_only: bool = False              # only the local owner at the CarlEgid window can approve
    model_flags: tuple[str, ...] = field(default_factory=tuple)

    @property
    def runs_without_owner(self) -> bool:
        return self.verdict in (ALLOW, ASK)


@dataclass(frozen=True)
class CarlEgidIdentity:
    """CarlEgid's own windows: its processes, its program and window names."""

    pids: frozenset[int] = frozenset()
    names: tuple[str, ...] = ("carlegid",)

    @classmethod
    def here(cls) -> "CarlEgidIdentity":
        return cls(pids=frozenset({os.getpid(), os.getppid()}))

    def owns(self, target: Target | None) -> bool:
        if target is None:
            return False
        if target.pid is not None and target.pid in self.pids:
            return True
        where = f"{target.app} {target.window}".lower()
        return any(name in where for name in self.names) or bool(re.search(r"(localhost|127\.0\.0\.1):878\d", where))


# --------------------------------------------------------------------------- #
# The decision
# --------------------------------------------------------------------------- #

def _secret_field(target: Target | None) -> str:
    if target is None:
        return ""
    if target.secret or target.role in SECRET_ROLES:
        return "password"
    text = f"{target.name} {target.description}"
    for kind, pattern in (("one-time code", OTP_HINTS), ("payment card", CARD_HINTS), ("bank account", IBAN_HINTS),
                          ("password", PASSWORD_HINTS)):
        if pattern.search(text):
            return kind
    return ""


def _single_line(target: Target | None) -> bool | None:
    if target is None:
        return None
    if target.multiline is not None:
        return not target.multiline
    if target.role in MULTILINE_ROLES:
        return False
    if target.role in SINGLE_LINE_ROLES:
        return True
    return None


def _text_field(target: Target | None) -> bool:
    """A field that takes text (Delete removes a character there), as far as its role tells."""
    return target is not None and (target.role in SINGLE_LINE_ROLES or target.role in MULTILINE_ROLES)


def _click_reasons(action: DesktopAction, target: Target | None, found: list) -> None:
    if target is None or not (target.role or target.name):
        found.append((CONFIRM, "unknown", "the element under the pointer is not identified"))
        return
    texts = target.texts()
    kind = commit_words(texts)
    if kind:
        found.append((CONFIRM, kind, f"\"{target.name}\" commits ({kind})"))
    if CLOSE_WORDS.search(texts):
        found.append((CONFIRM, "close", f"\"{target.name}\" closes or quits"))
    if TRASH_WORDS.search(texts):
        found.append((CONFIRM, "delete", f"\"{target.name}\" moves to the trash"))
    if GRANT_WORDS.search(texts):
        found.append((CONFIRM, "grant", f"\"{target.name}\" grants access or shares data"))
    if target.role in BUTTON_ROLES and SENSITIVE_PAGE.search(target.window or ""):
        found.append((CONFIRM, "submit", f"a button of the sensitive window \"{target.window}\""))


def _key_reasons(action: DesktopAction, target: Target | None, found: list) -> None:
    keys = normalise_keys(action.keys)
    if keys in NEVER_KEYS or any(pattern.search(keys) for pattern in NEVER_KEY_PATTERNS):
        found.append((REFUSE, "system", f"{action.keys} locks, ends or switches the session: never sent"))
        return
    if keys in RUN_DIALOG_KEYS:
        found.append((CONFIRM, "run_dialog", f"{action.keys} opens a run dialog"))
    if keys in CLOSE_KEYS:
        found.append((CONFIRM, "close", f"{action.keys} closes a window or quits a program"))
    if keys in SUBMIT_COMBOS:
        found.append((CONFIRM, "submit", f"{action.keys} sends in most programs"))
    elif keys in ENTER_KEYS:
        single = _single_line(target)
        if target is not None and target.submits is True:
            found.append((CONFIRM, "submit", "Enter submits this field"))
        elif single is not False and not (target is not None and target.submits is False):
            found.append((CONFIRM, "submit", "Enter in a field that may submit (single-line or unknown)"))
    if keys in DELETE_KEYS and (keys == "shift+delete" or not _text_field(target)):
        found.append((CONFIRM, "delete", f"{action.keys} deletes the selected item"
                                         + (" without the trash" if keys == "shift+delete" else "")))
    if _secret_field(target):
        found.append((CONFIRM, "secret", f"keys into a {_secret_field(target)} field"))


def _type_reasons(action: DesktopAction, target: Target | None, found: list) -> None:
    secret = _secret_field(target)
    if secret:
        found.append((CONFIRM, "secret", f"typing into a {secret} field"))
    value = sensitive_text(action.text.strip())
    if value:
        found.append((CONFIRM, "secret", f"the text is a {value}"))
    if "\n" in action.text or "\r" in action.text:
        single = _single_line(target)
        if single is not False or (target is not None and target.submits):
            found.append((CONFIRM, "submit", "a newline typed into a field that may submit acts as Enter"))
    if target is None:
        found.append((ASK, "unknown", "typing into the focused window"))


def decide(action: DesktopAction, policy: str = "ask", carlegid: CarlEgidIdentity | None = None, *,
           mode: str | None = None, via: str = "input", scope_apps=()) -> GateDecision:
    """The verdict of one desktop action: the most severe of every rule that matches; at least the tool's policy.
    mode (DESK-04, a session's): an acting step in guide, a pointer / keyboard step in background, an unknown mode
    are refused here too, whatever else the step is (None = today's tools, no mode)."""
    if action.kind not in KINDS:
        return GateDecision(REFUSE, "kind", (f"unknown desktop action {action.kind!r}",), False, True)
    carlegid = carlegid or CarlEgidIdentity.here()
    target = action.target
    found: list[tuple[str, str, str]] = []
    if mode is not None:
        from engine.tools.desktop import modes

        why = modes.refusal(mode, action.kind, via, target.app if target else "", scope_apps)
        if why:
            found.append((REFUSE, "mode", why))
    if carlegid.owns(target) or carlegid.owns(action.destination):
        found.append((REFUSE, "carlegid", "CarlEgid's own window or confirmation card is never a target"))
    elif action.kind in ("close_window", "quit_app"):
        found.append((CONFIRM, "close", f"{action.kind.replace('_', ' ')}: {target.window if target else ''}"))
    elif action.kind in ("click", "double_click", "right_click", "middle_click"):
        _click_reasons(action, target, found)
    elif action.kind == "key":
        _key_reasons(action, target, found)
    elif action.kind == "type":
        _type_reasons(action, target, found)
    elif action.kind == "drag":
        _click_reasons(action, target, found)
        if action.destination is not None:
            _click_reasons(action, action.destination, found)
    for flag in action.model_flags:
        if flag and flag.lower() not in ("safe", "none", "low"):       # a flag can only add a risk
            found.append((CONFIRM, "model_flag", f"the model flagged a risk: {flag}"))
    base = ALLOW if policy == "auto" else ASK
    verdict = max([base] + [item[0] for item in found], key=SEVERITY.__getitem__)
    strongest = [item for item in found if item[0] == verdict]
    risk = strongest[0][1] if strongest else ""
    return GateDecision(verdict=verdict, risk=risk, reasons=tuple(item[2] for item in found),
                        full_access_applies=verdict in (ALLOW, ASK), owner_only=verdict == CONFIRM,
                        model_flags=tuple(action.model_flags))
