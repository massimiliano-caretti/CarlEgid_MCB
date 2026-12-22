"""
The text of `carlegid desktop ...` (carlegid_cli/desktop.py): one answer of the engine as plain lines, and the console
view of `carlegid desktop status --watch` (mode, target, next step, last verdict), plain text that a terminal, a log or
a screen reader can read. Pure: no request, no terminal codes.
"""

from __future__ import annotations

from typing import Any

MODE_NAMES = {"guide": "Guida", "simulation": "Simulazione", "background": "In background", "direct": "Diretta"}


def _target(target: Any) -> str:
    if isinstance(target, dict):
        words = f"{target.get('role') or 'element'} \"{target.get('name') or ''}\""
        where = f" in \"{target['window']}\"" if target.get("window") else ""
        centre = target.get("centre") or []
        at = f" at ({centre[0]}, {centre[1]})" if len(centre) == 2 else ""
        return words + where + at
    return str(target or "")


def _session(state: dict) -> str:
    session = state.get("session")
    if not session:
        return "none running (the next step opens or resumes one)"
    minutes = round(int(session.get("seconds_left") or 0) / 60)
    return f"{session.get('state', 'active')}, {session.get('steps', 0)} steps, {minutes} min left"


def console(state: dict, now: str = "") -> str:
    """The console view: what a glance at the terminal must tell (the live status of the chat's desktop)."""
    mode = str(state.get("mode") or "guide")
    paused = state.get("paused")
    lines = [f"CarlEgid Desktop - chat {state.get('chat_id', '')}" + (f"   ({now})" if now else ""),
             f"  Desktop      {'ON' if state.get('on') else 'OFF'}",
             f"  Mode         {MODE_NAMES.get(mode, mode)} - {state.get('mode_label') or mode}",
             f"  Session      {_session(state)}" + ("  [a turn is using it]" if state.get("busy") else "")]
    if paused:
        lines.append(f"  PAUSED       by {paused.get('by') or paused.get('source')}: nothing is sent; "
                     "only the owner resumes")
    lines += [f"  Target       {state.get('target') or '-'}",
              f"  Next step    {state.get('next') or '-'}",
              f"  Last step    {state.get('last_status') or '-'}",
              f"  Last verdict {state.get('last_verdict') or '-'}"]
    note = state.get("annotation")
    if isinstance(note, dict):
        lines.append(f"  Annotation   {_target(note.get('target'))}" + (f": {note['note']}" if note.get("note") else ""))
    if state.get("direct_why") and mode != "direct":
        lines.append(f"  Diretta      {state['direct_why']}")
    return "\n".join(lines)


def render(answer: dict) -> str:
    command, status = answer.get("command", ""), str(answer.get("status") or "")
    if command in ("status", "start", "pause", "resume", "stop"):
        return console(answer)
    if command == "doctor":
        keys = ("desktop", "session_kind", "input_backend", "direct", "double_escape", "client_interface", "ask_per_app")
        return "\n".join(f"{key.replace('_', ' '):<16} {answer.get(key)}" for key in keys if key in answer)
    if command == "observe":
        lines = [answer.get("notice", "")]
        if answer.get("injection_warning"):
            lines.append(f"WARNING: {answer['injection_warning']}")
        lines.append("Windows:")
        lines += [f"  {'*' if window.get('active') else ' '} {window.get('title')} ({window.get('app')})"
                  for window in answer.get("windows") or []]
        if answer.get("private_windows"):
            lines.append(f"  ({answer['private_windows']} private window(s), never read)")
        lines.append(f"Elements of \"{answer.get('window') or '-'}\":")
        for element in answer.get("elements") or []:
            text = f" = \"{element['text']}\"" if element.get("text") else ""
            lines.append(f"  {element.get('role')} \"{element.get('name')}\"{text}")
        return "\n".join(lines)
    if command == "locate":
        if status == "found":
            return f"found: {_target(answer.get('target'))}"
        candidates = "".join(f"\n  {index}. {_target(found)}" for index, found in
                             enumerate(answer.get("candidates") or [], 1))
        return f"{status}: {answer.get('why', '')}{candidates}"
    if command == "verify":
        return f"{status}: {answer.get('evidence', '')}"
    if command == "history":
        lines = []
        for line in answer.get("lines") or []:
            what = " ".join(str(line[key]) for key in ("kind", "action", "command", "summary", "target", "verdict",
                                                      "reason", "detail") if line.get(key))
            lines.append(f"{line.get('status', ''):<18} {what}".rstrip())
        return "\n".join(lines) or "(no desktop step yet in this chat)"
    if command == "annotate":
        return f"{status}: {_target(answer.get('target'))}" + (f": {answer['note']}" if answer.get("note") else "")
    sent = "sent" if answer.get("sent") else "nothing sent"
    head = f"{status} ({answer.get('mode', '')}, {sent})"
    if answer.get("verdict"):
        head += f" - gate: {answer['verdict']}"
    return head + (f"\n{answer['message']}" if answer.get("message") else "") + \
        (f"\n{answer['why']}" if answer.get("why") else "")
