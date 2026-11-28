"""
Conversational default style of the conversation turns (engine/assistant/style/output_styles.py conversation_default_style,
agent.default_output_style_conversation, applied in engine/agents/chat/runner.py):

  - the built-in "conversational" style exists and is listed with the others;
  - a conversation turn that chose no style gets its directives; a coding turn never does (same decision as the
    instruction files: the turns without CarlEgid.md in a chat bound to a folder, the non-coding turns elsewhere);
  - an explicit style ("default" included), a persona, a profile with its own directives and voice mode win;
  - setting "" (or "default"): every turn is byte-identical to the same turn without the feature; coding turns are
    byte-identical whatever the setting;
  - the style is part of the chat's stable prompt snapshot: the same for every conversation turn, no refresh.
"""

from __future__ import annotations

from engine.assistant.style.output_styles import BUILTIN_STYLES, conversation_default_style
from engine.assistant.style.personas import effective_profile
from tests.unit.coding.workspace.test_layers_chat_notes import (ANSWER, BACK_TO_CODE, HARDWARE, chat, setup, system_of,
                                               three_turns, turn)

CONVERSATIONAL = next(s for s in BUILTIN_STYLES if s.id == "conversational")
MARK = "Output style \"Conversational\""
SECTION = f"## Style requested for this chat\n{MARK}: {CONVERSATIONAL.directives}"
SECOND_TOPIC = "e quanto costa spedirlo in Italia? meteo permettendo"


def stable_prompt_decisions(runner, conversation_id):
    result = []
    for run in runner.task_store.runs(conversation_id):
        result += [e for e in runner.task_store.events(run["id"])
                   if e["kind"] == "decision" and e.get("type") == "stable_prompt"]
    return result


# --------------------------------------------------------------------------- #
# The style and the precedence rules
# --------------------------------------------------------------------------- #

def test_builtin_style_and_directives():
    assert CONVERSATIONAL.builtin and CONVERSATIONAL.label == "Conversational"
    text = CONVERSATIONAL.directives
    assert "prose" in text and "table" in text and "list" in text and "headings" in text and "concise" in text


def test_default_style_only_for_conversation_turns():
    assert conversation_default_style("conversational", True) == "conversational"
    assert conversation_default_style("conversational", False) is None
    assert conversation_default_style("", True) is None
    assert conversation_default_style("default", True) is None
    assert conversation_default_style(None, True) is None


def test_explicit_style_persona_profile_and_voice_win(services):
    def directives(**kwargs):
        options = dict(profile_id=None, persona_id=None, user_id=None)
        options.update(kwargs)
        return effective_profile(services.profiles, services.personas, options.pop("profile_id"),
                                 options.pop("persona_id"), options.pop("user_id"),
                                 styles=services.output_styles, **options).directives

    assert MARK in directives(default_style_id="conversational")
    assert directives(default_style_id=None) == directives() == ""
    # An explicit style replaces the default; an explicit "default" means no style at all
    structured = directives(style_id="structured", default_style_id="conversational")
    assert "Structured" in structured and MARK not in structured
    assert directives(style_id="default", default_style_id="conversational") == ""
    # A profile with its own directives, a persona, voice mode: the default style gives way
    assert MARK not in directives(profile_id="precise", default_style_id="conversational")
    persona = next(p for p in services.personas.list(None) if p.id != "assistant")
    assert MARK not in directives(persona_id=persona.id, default_style_id="conversational")
    assert MARK not in directives(voice_mode=True, default_style_id="conversational")


# --------------------------------------------------------------------------- #
# ChatRunner
# --------------------------------------------------------------------------- #

def test_folder_chat_conversation_gets_it_coding_does_not(services, tmp_path):
    project, runner, fake, selected = setup(services, tmp_path)
    assert services.settings.agent.default_output_style_conversation == "conversational"
    conversation = chat(services, project)
    first, second, third = three_turns(runner, fake, conversation)
    assert [kwargs.get("coding") for kwargs in selected] == [True, False, True]
    assert all(MARK not in system_of(r) for r in first + third if system_of(r))
    assert all(SECTION in system_of(r) for r in second if system_of(r))


def roomy_context(services, num_ctx=32768):
    """
    A context where the three turns never compact the chat's window. The window is shared by the chat's turns, and
    a conversation turn with the style section has that many fewer tokens of history room: in a nearly full window
    it may compact one turn earlier than without the style, and the next coding turn then legitimately carries a
    different history. What the setting must never change is what a coding turn itself sends.
    """
    import asyncio
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    async def options_for(*args, **kwargs):
        return {"num_ctx": num_ctx}

    asyncio.run(services.models.get(MODEL)).context_length = num_ctx
    services.memory_planner.options_for = options_for
    services.context_builder._default_num_ctx = num_ctx


def test_coding_turns_are_byte_identical_whatever_the_setting(services, tmp_path, frozen_clock):
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    project, runner, fake, _ = setup(services, tmp_path)
    roomy_context(services)
    with_style = chat(services, project)
    turns_on = three_turns(runner, fake, with_style)
    services.settings.agent.default_output_style_conversation = ""
    without_style = chat(services, project)
    turns_off = three_turns(runner, fake, without_style)
    ids = (with_style["id"], without_style["id"])
    for index in (0, 2):                                   # the coding turns
        assert [stable(system_text(m), *ids) for m in turns_on[index]] == \
               [stable(system_text(m), *ids) for m in turns_off[index]]
    # The conversation turn differs exactly by the style section
    on, off = (stable(system_of(t[1][0]), *ids) for t in (turns_on, turns_off))
    assert MARK not in off and on.replace(f"\n\n{SECTION}", "", 1) == off


def test_setting_off_is_byte_identical_to_before(services, tmp_path, monkeypatch, frozen_clock):
    """Setting "" / "default": the requests equal those of a runner where the default style does not exist."""
    from tests.unit.memory.test_coding_agent_skills import stable
    from tests.unit.agents.chat.test_workflow_examples import system_text

    import engine.agents.chat.preparation as preparation

    project, runner, fake, _ = setup(services, tmp_path)
    results, ids = [], []
    for value in ("", "default", None):
        if value is None:                                  # the feature removed altogether
            monkeypatch.setattr(preparation, "conversation_default_style", lambda setting, conversation: None)
            services.settings.agent.default_output_style_conversation = "conversational"
        else:
            services.settings.agent.default_output_style_conversation = value
        conversation = chat(services, project)
        ids.append(conversation["id"])
        results.append(three_turns(runner, fake, conversation))
    rendered = [[[stable(system_text(m), *ids) for m in requests] for requests in turns] for turns in results]
    assert rendered[0] == rendered[1] == rendered[2]
    assert all(MARK not in text for turns in rendered for requests in turns for text in requests)


def test_explicit_style_wins_in_a_conversation_turn(services, tmp_path):
    project, runner, fake, _ = setup(services, tmp_path)
    conversation = chat(services, project)
    requests = turn(runner, fake, conversation, HARDWARE, [ANSWER], output_style="structured")
    assert "Output style \"Structured\"" in system_of(requests[0]) and MARK not in system_of(requests[0])
    requests = turn(runner, fake, conversation, SECOND_TOPIC, [ANSWER], output_style="default")
    assert "Output style" not in system_of(requests[0])


def test_everyday_chat_without_folder(services, tmp_path):
    from tests.unit.agents.chat.test_workflow_examples import MODEL

    _, runner, fake, _ = setup(services, tmp_path)
    conversation = services.conversations.create_conversation(model=MODEL)       # no code folder
    a = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    b = turn(runner, fake, conversation, SECOND_TOPIC, [ANSWER])
    assert SECTION in system_of(a[0]) and system_of(a[0]) == system_of(b[0])
    # A coding request in the same chat: no conversational style
    coding = turn(runner, fake, conversation, "Write a Python function that parses a CSV file and fix the bug", [ANSWER])
    assert MARK not in system_of(coding[0])


def test_snapshot_is_stable_across_conversation_turns(services, tmp_path):
    project, runner, fake, _ = setup(services, tmp_path)
    assert services.settings.agent.stable_prompt_per_chat
    conversation = chat(services, project)
    a = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    b = turn(runner, fake, conversation, SECOND_TOPIC, [ANSWER])
    c = turn(runner, fake, conversation, "e il meteo a Roma domani per il viaggio?", [ANSWER])
    systems = [system_of(r[0]) for r in (a, b, c)]
    assert SECTION in systems[0] and len(set(systems)) == 1
    decisions = stable_prompt_decisions(runner, conversation["id"])
    assert [d.get("refreshed") for d in decisions] == [True, False, False]
    # Back to code and to conversation: the conversation snapshot comes back with the very same style section
    code = turn(runner, fake, conversation, BACK_TO_CODE, [ANSWER])
    d = turn(runner, fake, conversation, HARDWARE, [ANSWER])
    assert MARK not in system_of(code[0]) and SECTION in system_of(d[0])

