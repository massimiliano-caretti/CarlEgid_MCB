"""
The turn notes of the stray-message check (agent.stray_message_check): English, short, appended to the turn note
(hints_note) at the first request of the turn, never changed afterwards (prompt-cache contract).

  ask_note        the message may be a mistake: ONE ask_user question with the plausible readings (the most likely
                  first), always with the ignore-and-continue option; or, when the task's one question is already
                  spent, no question: act only on a clear cheap reading, else say so and continue
  ignore_note     the user said to ignore it: say so in one line and continue the work in progress exactly there
  explained_note  a later event explains it (the chat renamed to that text, a command run with it, a folder or file
                  created with that name): one line, once
"""

from __future__ import annotations

from engine.agents.intent import stray_message as S

IGNORE_WITH_WORK = "Ignore it and continue the current work"
IGNORE_IDLE = "Ignore it (sent by mistake)"
MAX_READINGS = 4
MAX_QUOTE = 160

ASK_NOTE = """## Message that may be a mistake
The user's message is only: "{text}"{why}{progress}. It may be a mistake or incomplete. Do not start new work on a guess \
and do not stop the work in progress. Ask ONE ask_user question: the plausible meanings below as options (the most \
likely first, as recommended, each with a one-line detail), always including "{ignore}"; then end the turn. If the \
meaning is clear from the context, act on it instead and say in one line how you read it.
Plausible meanings:
{readings}"""

NO_ASK_NOTE = """## Message that may be a mistake
The user's message is only: "{text}"{why}{progress}. It may be a mistake or incomplete. A question was already asked for \
this task: do not ask another. If one meaning below is clear and costs no work to act on, act on it and say in one line \
how you read it; otherwise say in one short line that you take it as a possible mistake and continue the work in \
progress. Do not start new work on a guess.
Plausible meanings:
{readings}"""

IGNORE_NOTE = """## Message to ignore
The user said to ignore the message "{text}": say so in one short line and continue the work in progress exactly where \
it stopped ({progress}), without re-discussing it."""

IGNORE_IDLE_NOTE = """## Message to ignore
The user said to ignore the message "{text}": say so in one short line, without re-discussing it."""

EXPLAINED_NOTE = """## Earlier message explained
The earlier message "{text}" is explained: {event}. Say it in one short line if useful, then continue."""

_WHY = {
    S.PASTED: " (a pasted {paste} with no request)",
    S.CUT_OFF: " (it looks cut off: it ends with {ends_with})",
    S.REVERSAL: " (it reverses something without saying what to do instead)",
    S.DANGLING: " (it refers to something earlier, but this chat has nothing before it)",
    S.LANGUAGE: " (in {language}, while the chat is in {chat_language})",
}


def quote(text: str) -> str:
    """The message as quoted in a note: one line, at most MAX_QUOTE characters."""
    flat = " ⏎ ".join(line.strip() for line in str(text or "").strip().splitlines() if line.strip())
    return flat if len(flat) <= MAX_QUOTE else flat[:MAX_QUOTE] + "..."


# --------------------------------------------------------------------------- #
# The plausible readings of each kind
# --------------------------------------------------------------------------- #

def _match_readings(matches: list[S.Match], working: bool) -> list[str]:
    readings: list[str] = []
    for match in matches:
        if match.kind == "folder":
            readings += [f"Use the folder {match.detail} for the current work (e.g. save the todo list or the results "
                         "there)", f"Analyse the project in {match.detail}"] if working else \
                [f"Open or analyse the folder {match.detail}"]
        elif match.kind == "file":
            readings.append(f"Open or use the file {match.detail}")
        elif match.kind == "project":
            readings.append(f'Work in the project "{match.label}"')
        elif match.kind == "title":
            readings.append("It is this chat's own name, typed here by mistake")
        elif match.kind == "command":
            readings.append(f"Run the {match.label} command (it works only typed with the slash)")
        elif match.kind == "option":
            readings.append(f'The option "{match.label}" of the earlier question')
        elif match.kind == "memory":
            readings.append(f'The memory "{match.label}"')
    return readings


def _command_readings(detail: dict) -> list[str]:
    name, argument = detail.get("command", ""), detail.get("argument", "")
    typed = f"/{name} {argument}".strip()
    if detail.get("unknown"):
        return [f"A command that does not exist here (/{name}): the user may have meant another one",
                f'Something called "{name}" in the current work']
    if name == "rename" and argument:
        first = f'Rename this chat to "{argument}" (the user types {typed})'
    else:
        first = f"The {typed} command{' misspelt' if detail.get('typo') else ''} (it works only typed with the slash)"
    return [first, f'Something called "{argument or name}" in the current work']


def readings(ambiguity: S.Ambiguity, situation: S.Situation) -> list[str]:
    """The plausible meanings of the message, the most likely first (the ignore option is added by the note)."""
    kind, detail, working = ambiguity.kind, ambiguity.detail, bool(situation.work)
    if kind == S.PASTED:
        what = detail.get("paste")
        found = {"error": ["Fix this error (it may come from the current work)", "Explain what the error means"],
                 "log": ["Find the problem in this log", "Use it for the current work"]}.get(
            what, ["Use or review this code in the current work", "Explain this code"])
        return found + ["It was meant for another window"]
    if kind == S.CUT_OFF:
        return ["It was sent before it was finished: the user will write the rest",
                "Do what it says with what is there"]
    if kind == S.COMMAND:
        return (_command_readings(detail) + _match_readings(ambiguity.matches, working))[:MAX_READINGS]
    if kind == S.REVERSAL:
        return ["Stop the current work and wait for new instructions", "Undo the last change",
                "Take the other option that was being weighed"]
    if kind == S.DANGLING:
        return ["It refers to another chat or an earlier task: the user will say which",
                "A new task: the user will describe it"]
    if kind == S.LANGUAGE:
        language = detail.get("language", "")
        return ["It was meant for another chat or person", f"Answer it in {language}",
                f"Continue the chat in {language} from now on"]
    found = _match_readings(ambiguity.matches, working)
    shape = detail.get("shape", "")
    if shape == "url":
        found.append("Read the page and use it for the current work")
    elif shape in ("path", "file") and not ambiguity.matches:
        found.append(f"Open or use {ambiguity.text.strip()} in the current work")
    if shape in ("identifier", "") and len(ambiguity.text) <= 60:
        found.append("A new name for this chat (the /rename command)")
    if shape == "identifier" and situation.coding:
        found.append("A name in the code to look up")
    found.append("Just a reference to keep in mind, no action")
    return list(dict.fromkeys(found))[:MAX_READINGS]


# --------------------------------------------------------------------------- #
# The notes
# --------------------------------------------------------------------------- #

def _why(ambiguity: S.Ambiguity) -> str:
    if ambiguity.kind == S.NAME:
        names = ", ".join(f"{m.kind} {m.detail or m.label}" for m in ambiguity.matches[:2])
        return f" (the same as the {names})"
    if ambiguity.kind == S.COMMAND:
        detail = ambiguity.detail
        how = "misspelt" if detail.get("typo") else "unknown" if detail.get("unknown") else "without the slash"
        return f" (it looks like the /{detail.get('command')} command, {how})"
    template = _WHY.get(ambiguity.kind, "")
    return template.format(**ambiguity.detail) if template else ""


def ignore_label(situation: S.Situation) -> str:
    return IGNORE_WITH_WORK if situation.work else IGNORE_IDLE


def ask_note(ambiguity: S.Ambiguity, situation: S.Situation, *, may_ask: bool = True) -> str:
    """The note of a message that may be a mistake (may_ask False: the task's one question is already spent)."""
    meanings = readings(ambiguity, situation)
    if may_ask:
        meanings.append(ignore_label(situation))
    template = ASK_NOTE if may_ask else NO_ASK_NOTE
    return template.format(text=quote(ambiguity.text), why=_why(ambiguity), ignore=ignore_label(situation),
                           progress=f" while {situation.work}" if situation.work else "",
                           readings="\n".join(f"- {meaning}" for meaning in meanings))


def ignore_note(text: str, progress: str) -> str:
    if not progress:
        return IGNORE_IDLE_NOTE.format(text=quote(text))
    return IGNORE_NOTE.format(text=quote(text), progress=progress)


def explained_note(text: str, event: str) -> str:
    return EXPLAINED_NOTE.format(text=quote(text), event=event)
