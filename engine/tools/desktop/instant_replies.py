"""
The owner-facing replies of DESK-09's instant desktop commands (instant.py): one short line, saved as the turn's
answer, in the language the owner used (Italian or English: the grammar's own), translated with the interface's
catalogs (interface/i18n/<code>.json; engine.core.i18n.localized). Imported only with instant.py, never at start-up.
"""

from __future__ import annotations

from engine.core.i18n import localized, mark, msg

# What the command does (the {what} of every reply)
SCROLLS = {"down": mark("scroll down ({clicks} steps)"), "up": mark("scroll up ({clicks} steps)"),
           "left": mark("scroll left ({clicks} steps)"), "right": mark("scroll right ({clicks} steps)")}
TYPE = mark("type “{text}”")
PRESS = mark("press {keys}")
VERBS = {"new_tab": mark("open a new tab"), "close_tab": mark("close the tab"), "next_tab": mark("go to the next tab"),
         "previous_tab": mark("go to the previous tab"), "reopen_tab": mark("reopen the last closed tab"),
         "tab_n": mark("go to tab {number}"), "zoom_in": mark("zoom in"), "zoom_out": mark("zoom out"),
         "zoom_reset": mark("reset the zoom"), "find": mark("open the find bar"), "back": mark("go back a page"),
         "forward": mark("go forward a page"), "reload": mark("reload the page")}
CLICKS = {("left", 1): mark("click at the pointer"), ("left", 2): mark("double-click at the pointer"),
          ("right", 1): mark("right-click at the pointer"), ("middle", 1): mark("middle-click at the pointer")}
OPENS = {"open_app": mark("open the app {name}"), "open_folder": mark("open the folder {name}"),
         "open_url": mark("open the site {name}")}

# The replies
DONE = mark("Done: {what}.")
FAILED = mark("It did not work: {what}.")
GUIDED = mark("Guide mode, nothing was sent: {what}. Do it yourself, or pick another mode next to Desktop.")
WOULD_CONFIRM = mark("It would need your explicit confirmation.")
SIMULATED_RUN = mark("Simulation, nothing was sent: {what}. The safety check would let it run.")
SIMULATED_CONFIRM = mark("Simulation, nothing was sent: {what}. The safety check would ask your explicit "
                         "confirmation.")
NOT_IN_BACKGROUND = mark("Not possible in background: {what}. Nothing was sent, and it is never switched to Direct "
                         "by itself.")
CARLEGID = mark("Not sent: the target is CarlEgid's own window.")
SYSTEM_KEYS = mark("Not sent: {keys} would lock, end or switch your session.")
PRIVATE = mark("Not sent: {app} is a private program, never used by CarlEgid.")
REFUSED = mark("Not sent: the safety check refuses {what}.")
NOT_CONFIRMED = mark("Not sent: {what} was not confirmed.")
STALE = mark("Not sent: the target changed meanwhile. Say it again.")
STOPPED = mark("Stopped: nothing more was sent.")
BUSY = mark("Not sent: the desktop is in use by another chat.")
DESKTOP_STOPPED = mark("Not sent: the desktop was stopped. Turn Desktop off and on again in the top bar to resume.")
NO_SESSION = mark("Not sent: the desktop session could not start.")
LIMIT = mark("Not sent: this chat reached its Desktop limit. Turn Desktop off and on again in the top bar to start "
             "again.")
NO_POINTER = mark("Not sent: the pointer's position cannot be read here.")
NO_TARGET = mark("Not sent: nothing to act on was found for {what}.")
WINDOW = mark("Window: “{window}”.")
TEXT_SHOWN = 60                                      # characters of a dictation repeated in the reply


def _say(template: str, language: str, **params) -> str:
    return localized(msg(template, **params), language)


def what(command, opened: tuple[str, str] | None, language: str) -> str:
    """The command in the owner's words: "scroll down (5 steps)", "type “ciao”", "open the app Calculator"."""
    if command.kind == "scroll":
        return _say(SCROLLS[command.direction], language, clicks=command.clicks)
    if command.kind == "type":
        text = command.text if len(command.text) <= TEXT_SHOWN else command.text[:TEXT_SHOWN - 1] + "…"
        return _say(TYPE, language, text=text)
    if command.kind == "key":
        if command.verb in VERBS:
            return _say(VERBS[command.verb], language, number=command.number) if command.verb == "tab_n" \
                else _say(VERBS[command.verb], language)
        return _say(PRESS, language, keys=command.keys)
    if command.kind == "click":
        return _say(CLICKS.get((command.button, command.count), CLICKS[("left", 1)]), language)
    kind, name = opened or ("open_app", command.target)
    return _say(OPENS.get(kind, OPENS["open_app"]), language, name=name)


def compose(command, result, opened: tuple[str, str] | None = None) -> str:
    """The reply to the owner for this outcome (instant_steps.Result)."""
    language = command.lang
    words = what(command, opened, language)
    status = result.status
    if status == "done":
        line = _say(DONE, language, what=words)
    elif status == "guided":
        line = _say(GUIDED, language, what=words)
        if result.verdict == "confirm":
            line += " " + _say(WOULD_CONFIRM, language)
        elif result.verdict == "refuse":
            line = _say(REFUSED, language, what=words)
    elif status == "simulated":
        line = _say(SIMULATED_CONFIRM if result.verdict == "confirm" else SIMULATED_RUN, language, what=words)
    elif status == "not_in_mode":
        line = _say(NOT_IN_BACKGROUND, language, what=words)
    elif status == "not_permitted":
        line = _say(CARLEGID, language) if result.risk == "carlegid" else \
            _say(SYSTEM_KEYS, language, keys=command.keys) if result.risk == "system" else \
            _say(REFUSED, language, what=words)
    elif status in ("not_confirmed", "needs_confirmation"):
        line = _say(NOT_CONFIRMED, language, what=words)
    elif status == "stale":
        line = _say(STALE, language)
    elif status == "stopped":
        line = _say(STOPPED, language)
    elif status == "busy":
        line = _say(BUSY, language)
    elif status == "desktop_stopped":
        line = _say(DESKTOP_STOPPED, language)
    elif status == "no_session":
        line = _say(NO_SESSION, language)
    elif status == "limit":
        line = _say(LIMIT, language)
    elif status == "private":
        line = _say(PRIVATE, language, app=result.app)
    elif status == "no_pointer":
        line = _say(NO_POINTER, language)
    elif status == "no_target":
        line = _say(NO_TARGET, language, what=words)
    elif status == "failed":
        line = _say(FAILED, language, what=words)
    else:                                            # out_of_scope, injection_refused, nothing
        line = _say(REFUSED, language, what=words)
    if result.window and status in ("done", "guided", "simulated", "failed"):
        line += " " + _say(WINDOW, language, window=result.window[:80])
    return line
