"""
Settings of delegation (engine/agents/delegation): how the main agent hands a task to a sub-agent and gets it back.
A base class of AgentSettings (agent.py), read as `settings.agent.<name>` like every other agent setting.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class DelegationSettings:
    # Delegation (engine/agents/delegation): how the main agent hands a task to a sub-agent and gets it back.
    # delegation_brief: the sub-agent's first message also carries the user's request verbatim, the attached files,
    # the Intent Contract and the last two user messages (~600 tokens at most; false = the delegated task alone).
    # delegation_acceptance: a structured outcome (status, steps, tool errors) heads the report and a deterministic
    # check (plus one side question on non-trivial tasks) decides whether the run did the task; delegation_retry:
    # ONE retry of a failed run as a continuation of the same run: auto = effort normal or higher | on | off.
    # delegation_outcomes: the run page records, per offered agent, whether the model chose it (tunes the offers).
    # delegation_guided: files_mentions = one agent offered by an attached file / @mention -> "delegate to it" |
    # all = also by trigger words | off = the soft line as before. delegation_model_residency: a sub-agent's own
    # model only when it is loaded or fits next to the loaded one (no swap), except with deep / heavy effort.
    # delegation_resume: delegate_task(continue=<run>) continues a finished run of the chat, this turn or later (kept
    # on disk: delegation/run_records.py; off: `continue` costs ~42 schema tokens a turn). nested_delegation: a domain
    # agent may call the helper agents it declares (can_call), depth 1, steps taken from its own budget
    delegation_brief: bool = True
    delegation_acceptance: bool = True
    delegation_retry: str = "auto"
    delegation_outcomes: bool = True
    delegation_guided: str = "files_mentions"
    delegation_model_residency: bool = True
    # delegation_packs: a built-in specialist's brief carries the instruction packs relevant to its task (the main
    # turn's matched / loaded ones, engine/agents/delegation/packs.py; none relevant = the brief as before)
    delegation_packs: bool = True
    delegation_resume: bool = False
    nested_delegation: bool = True
    # delegation_rewrite_retry: a finished run whose only problems are in its report text (the domain's report_check:
    # rows, figures or lines its tools already wrote and the report left out) gets its one retry as ONE model call
    # without tools that rewrites the report, also with fast effort (engine/agents/delegation/accept_run.py).
    # False = the retry as before: a continuation with tools, never with fast effort
    delegation_rewrite_retry: bool = False
    # delegation_wrap_up_note: a run delegated from a chat turn is told, once, when the turn's time
    # (chat_turn_seconds) is nearly over and when its last steps come (engine/agents/loop/turn_notices.py), like the
    # wrap-up note of the main run. False = it is closed at the time limit without being told
    delegation_wrap_up_note: bool = False
