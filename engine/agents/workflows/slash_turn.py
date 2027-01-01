"""
"/workflow:<name> [key=value ...]" typed by the user: the turn starts the run itself before its first request (the
person asked for it: no dialog of run_workflow, the consent for a foreign project's file still asked once), and the
invocation's note tells the model what happened, so it answers in a sentence and leaves the work to the run.
"/workflow:<name> resume [run]" resumes the newest failed or stopped run of that workflow (or the run named).
"""

from __future__ import annotations

from typing import Any

from engine.agents.workflows.discovery import PREFIX, parse_arguments
from engine.agents.workflows.starter import launch

STARTED_NOTE = ("{text}\nTell the user in one or two sentences that the workflow runs in the background and that its "
                "report comes when it finishes; do not do its work yourself and do not wait for it.")
REFUSED_NOTE = "The workflow could not start: {text}\nTell the user why, briefly, and what to change."


async def start(invocation: Any, context: Any) -> bool:
    """Starts (or resumes) the invoked workflow; the invocation's body becomes the outcome note. True = started."""
    inputs, resume_run = parse_arguments(invocation.arguments)
    started, text = await launch(context, invocation.name.removeprefix(PREFIX), inputs, resume_run)
    invocation.body = (STARTED_NOTE if started else REFUSED_NOTE).format(text=text)
    return started
