"""
A chat turn with a CodiCEBook open beside it (chat_turn.py, kind "notebook"): the code the user asks for goes INTO the
notebook's cells, and it is code a notebook can run.

Live 2026-12-15 (inkling-2-mini, "costruisci una calcolatrice con tanto di bottoni usa tkinter", then "correggi
l'errore"): about 20 minutes of run_python / write_file in the chat's workspace (a tkinter script, Xvfb, mocks of Tk)
and the notebook kept its one broken cell. A cell runs in a Jupyter kernel in a sandbox with no display: a desktop
window (tkinter, Qt, pygame, cv2.imshow) can never open there. So, in code:

    extra = context_of(settings, text, selection, action)   # joined to chat_turn.for_turn's context
    lines = note_lines(context)                             # the change line and the rule of the turn note
    steer = NotebookSteer.for_turn(context)                 # None unless the model may change the notebook

  the note      the cells numbered from 1 (edits/notebook_ops.py view) instead of the notebook.ipynb JSON, the cell ops
                of artifact_publish, and one short rule: the code into the cells, no desktop window, ipywidgets for
                controls (or: widgets are off, and the setting that turns them on), matplotlib for charts
  the steer     STEER_AT workspace calls (run_python, write_file, run_shell...) with the notebook unchanged: one note
                (loop.add_note) naming the call that writes the cells; CAP_AT: the next workspace call is NOT RUN, its
                result says why, until artifact_publish changes the notebook (then both counts start again)
Turns with another artifact, or none, never reach this module: their note and tools stay byte-identical.
"""

from __future__ import annotations

from typing import Any

KIND = "notebook"
WORKSPACE_TOOLS = frozenset({"run_python", "python_session", "run_shell", "shell_session", "write_file", "edit_file",
                             "multi_edit", "apply_patch"})
STEER_AT = 3                      # workspace calls with the notebook unchanged before the note
CAP_AT = 6                        # ... before the next one is refused
PLACE = "Put the code INTO its cells with these ops, never in workspace scripts or files."
RUNTIME = ("Cells run in a Jupyter kernel with no display: no desktop windows (tkinter, Qt, pygame, cv2.imshow). "
           "Charts: matplotlib, plt.show().")
WIDGETS_ON = " Buttons and controls: ipywidgets."
WIDGETS_OFF = (" Buttons and controls need ipywidgets, which are off: say the owner turns on "
               "interface.notebook_widgets in Settings.")
STEER_NOTE = ("[{count} workspace calls and the CodiCEBook is unchanged: the user wants the code in the notebook. Stop "
              "the scripts: call artifact_publish with artifact_id=\"{id}\" and ops=[{{\"op\": \"replace\", \"at\": "
              "<cell number>, \"text\": \"<the code>\"}}] (add: a new cell after at). No desktop windows: ipywidgets "
              "for buttons, matplotlib for charts.]")
REFUSAL = ("NOT RUN: {count} workspace calls and the CodiCEBook is still unchanged. Write the code into its cells now: "
           "artifact_publish with artifact_id=\"{id}\" and ops=[{{\"op\": \"replace\", \"at\": <cell number>, \"text\": "
           "\"<the code>\"}}]. Workspace tools run again after the notebook changes.")


def widgets_on(settings: Any) -> bool:
    return getattr(getattr(settings, "interface", None), "notebook_widgets", False) is True


def context_of(settings: Any, text: Any, selection: str) -> dict[str, Any]:
    """{source, cells, excerpt, truncated, widgets} of an open notebook: its cells numbered (with a selection, when
    the selected text is among them), else only the widgets switch (the note keeps the file or its excerpt)."""
    from engine.assistant.artifacts.chat_turn import MAX_NOTE_SOURCE_CHARS
    from engine.assistant.artifacts.edits.notebook_ops import view

    extra: dict[str, Any] = {"widgets": widgets_on(settings)}
    shown = view(text, MAX_NOTE_SOURCE_CHARS) if isinstance(text, str) else ""
    wanted = " ".join(str(selection or "").split())[:80]
    if shown and wanted and wanted not in " ".join(shown.split()):
        shown = ""                               # the selected text is not in the cells shown: its excerpt stays
    if shown:
        extra["excerpt"] = False
        extra.update({"source": shown, "cells": True, "outline": False, "truncated": shown.endswith("[...]")})
    return extra


def note_lines(context: dict[str, Any]) -> list[str]:
    """The change line (cell ops) when the model may change it, and the runtime rule (always, short)."""
    rule = RUNTIME + (WIDGETS_ON if context.get("widgets") else WIDGETS_OFF)
    if context.get("can_edit") is False or context.get("plan_complete") or context.get("action"):
        return [rule]
    from engine.assistant.artifacts.edits.notebook_ops import HOWTO

    return [f'To change it call artifact_publish with artifact_id="{context["id"]}", base_version={context["version"]} '
            f"and {HOWTO} Do it now, never ask for confirmation. {PLACE}", rule]


class NotebookSteer:
    """Workspace calls since the notebook last changed; the note at STEER_AT, the refusal from CAP_AT."""

    def __init__(self, artifact_id: str, steer_at: int = STEER_AT, cap_at: int = CAP_AT):
        self.artifact_id = artifact_id
        self.steer_at, self.cap_at = steer_at, cap_at
        self.count = 0
        self.noted = False
        self.refusals = 0

    @classmethod
    def for_turn(cls, context: dict[str, Any] | None) -> "NotebookSteer | None":
        """A steer for a notebook the model may change in this turn (no quick action, no finished plan), else None."""
        if not context or context.get("kind") != KIND or context.get("can_edit") is False:
            return None
        if context.get("action") or context.get("plan_complete"):
            return None
        return cls(str(context.get("id") or ""))

    def refusal(self, name: str) -> str:
        """Before a call runs: the refusal of a workspace call past the cap ("" = it runs)."""
        if name not in WORKSPACE_TOOLS or self.count < self.cap_at:
            return ""
        self.refusals += 1
        return REFUSAL.format(count=self.count, id=self.artifact_id)

    def observe(self, name: str, arguments: dict, ok: bool) -> str:
        """One finished call; the note to add ("" = none). A publish that changed this notebook starts again."""
        if name == "artifact_publish":
            target = str((arguments or {}).get("artifact_id") or self.artifact_id)
            if ok and target == self.artifact_id:
                self.count, self.noted = 0, False
            return ""
        if name not in WORKSPACE_TOOLS:
            return ""
        self.count += 1
        if self.count < self.steer_at or self.noted:
            return ""
        self.noted = True
        return STEER_NOTE.format(count=self.count, id=self.artifact_id)

    # Glue for the agent loop (engine/agents/loop/tools.py), as coding/strategies/probe_scripts.py

    def refuse(self, loop, call: dict) -> str:
        text = self.refusal(str(call.get("name") or ""))
        if text:
            loop._trace.event("notebook_steer", f"workspace call refused: {self.count} with the notebook unchanged",
                              problem=False)
        return text

    def after_call(self, loop, call: dict, result: Any, denied: bool) -> None:
        if denied:
            return
        note = self.observe(str(call.get("name") or ""), call.get("arguments") or {}, bool(getattr(result, "ok", False)))
        if note:
            loop.add_note(note)
            loop._trace.event("notebook_steer", f"{self.count} workspace calls with the notebook unchanged",
                              problem=False)
