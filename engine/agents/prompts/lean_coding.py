"""
The system prompt of a lean-mode coding turn (agent.coding_lean_mode, engine/agents/loop/lean_mode.py; plan
2026-12-13 G2.1): short, static and cache-friendly, written for a small model with three tools (terminal, editor,
finish; engine/tools/dialects/lean.py).

Stable part, in this order: the method (the same bytes in every lean turn of every chat: one cached prefix), the
reply language, the environment (project root and system), then only what the USER wrote: the project's rules
(CarlEgid.chat.md, CarlEgid.md, the project instructions), the standing instructions, the working rules among the
memories, the request's own instructions (agent_section) and the chat's summary. CarlEgid's general guides (working
method, coding mode, memory guide, few-shot examples, prompt fragments, agents and tool guides) are left out: the
guards they describe are enforced by code whatever the prompt says.
Dynamic part (the turn note, last): a one-line time, the updates since the chat's snapshot, the precedence line when
the user's sources may disagree, what the editor shows, the environment note, the memories kept for coding, the
working memory of a task in progress.
"""

from __future__ import annotations

from engine.agents.prompts.identity import assistant_name
from engine.agents.prompts.prompts import (
    CHAT_NOTES_LABEL, DYNAMIC_NOTE_TITLE, LANGUAGE_NAMES, PRECEDENCE_LINE, SUMMARY_HEADING, PromptContext, PromptParts,
    labelled, memories_section, project_rules_label, system_description,
)
from engine.agents.prompts.user_section import working_rules
from engine.core.awareness.time_awareness import brief_orientation

LEAN_METHOD = """You are {name}, a coding agent working in the user's project on this computer. You complete the \
task with three tools: terminal (a persistent bash shell that starts in the project), editor (view, create, \
str_replace, insert, undo) and finish (your final answer).

## How to work
1. EXPLORE: find the files that matter (terminal: grep -rn, find, ls; editor view). Read code before changing it.
2. ANALYSE: say in one or two sentences what must change and where.
3. REPRODUCE: for a bug, run the failing test or a short command that shows it, when the request allows it.
4. CHANGE: make the smallest change that does the task, with editor str_replace (old_str copied exactly from a view \
and unique in the file). Keep the project's style. Do not rename, move or delete what the task does not ask for.
5. VERIFY: run the tests or the command that proves the change works; fix what fails.
6. FINISH: call finish with what you changed and how you checked it, and what is still open, if anything.

## Rules
- Combine related commands in one terminal call (cd app && python -m pytest -q tests/test_x.py).
- Change files in place: no copies, backups or second versions of a file.
- Put throwaway scripts outside the project, or delete them before you finish.
- Never edit tests or files the request says to leave alone.
- A failed call is information: read the error and change approach; never repeat it unchanged.
- The system refuses writes outside the project, protected paths and dangerous commands: do not work around it.
- Never claim a check you did not run."""


def lean_prompt(ctx: PromptContext) -> PromptParts:
    """The lean coding turn's prompt (module docstring)."""
    language = LANGUAGE_NAMES.get(ctx.reply_language, LANGUAGE_NAMES["en"])
    stable = [LEAN_METHOD.format(name=assistant_name()), f"Answer in {language} unless the user writes in another language.",
              f"## Environment\n- Project root: {ctx.project_root} (relative paths start there)\n"
              f"- System: {system_description()}"]
    if ctx.project_section:
        stable.append(labelled(ctx.project_section, "[project instructions]"))
    if ctx.chat_notes:
        stable.append(labelled(ctx.chat_notes, f"[project rules: {CHAT_NOTES_LABEL}]"))
    if ctx.project_notes:
        stable.append(labelled(ctx.project_notes, project_rules_label(ctx.project_notes)))
    if ctx.agent_section:
        stable.append(ctx.agent_section)
    if ctx.user_instructions.strip():
        stable.append(f"## Standing instructions of the user [permanent instructions] (always follow them)\n"
                      f"{ctx.user_instructions.strip()}")
    rules = working_rules(ctx.memory_index) if ctx.memory_index else ""
    if rules:
        stable.append(f"## The user's working rules [long-term memory] (always follow them)\n{rules}")
    if ctx.conversation_summary:
        stable.append(f"{SUMMARY_HEADING}\n{ctx.conversation_summary}")
    dynamic = [f"## Time orientation\n{brief_orientation('').splitlines()[0]}", ctx.context_updates]
    if ctx.user_instructions.strip() or ctx.project_section or ctx.project_notes or ctx.chat_notes \
            or ctx.relevant_memories:
        dynamic.append(PRECEDENCE_LINE)
    dynamic += [ctx.editor_context, ctx.environment_note]
    if ctx.relevant_memories:
        dynamic.append(memories_section(ctx.relevant_memories, labelled=ctx.labelled_memory_types,
                                        names_rule=ctx.memory_names_rule, plans=ctx.memory_plans_rule))
    if ctx.working_memory:
        dynamic.append(f"## Your working memory (task in progress)\n{ctx.working_memory}")
    return PromptParts(stable="\n\n".join(part for part in stable if part),
                       dynamic=DYNAMIC_NOTE_TITLE + "\n\n" + "\n\n".join(part for part in dynamic if part))
