"""
Internal memory names out of the final answer (engine/memory/answer_names.py, memory.strip_names off by default) and
the prompt rule (memory.names_rule, prompts.py MEMORY_NAMES_RULE). The real case of 2026-10-16: an answer cited
"[user-interest-orchestral-compositions]" (a heading of the memories section) and "[project]
carlegid-ftir-tumor-segmentation-project" (a line of the memory index) like sources.

  - only exact names / labels given in this turn's prompt go; a web citation [1], a markdown link, a checkbox, a
    code block, a path and an ordinary hyphenated word stay;
  - the hook: off, coding, plan and delegated turns change nothing; on, the answer is withdrawn and streamed again;
  - the rule: off = the prompt byte-identical; on = one line under the index title and the memories' title.
"""

from __future__ import annotations

import asyncio
import types

import pytest

from engine.agents.prompts.prompts import MEMORY_NAMES_RULE, PromptContext, build_orchestrator_prompt
from engine.memory import answer_names

INDEX = ("- [user] user-interest-orchestral-compositions - User has an interest in orchestral compositions.\n"
         "- [project] carlegid-ftir-tumor-segmentation-project - Progetto di segmentazione di tumori FTIR.\n"
         "- [reference] e-mail - an ordinary word as a name")
NOTE = ("## Memories relevant to this request\n### user-hobbies [about the user] [memory, saved 2026-10-14, "
        "unconfirmed]\nThe user enjoys visual creation.")
NAMES, LABELS = answer_names.given(f"## Long-term memory index\n{INDEX}", NOTE)


def test_given_reads_the_index_and_the_headings():
    assert NAMES == {"user-interest-orchestral-compositions", "carlegid-ftir-tumor-segmentation-project", "e-mail",
                     "user-hobbies"}
    assert LABELS == {"user", "project", "reference", "about the user"}


@pytest.mark.parametrize("text, expected", [
    ("Voci cantanti [user-interest-orchestral-compositions]. 😊", "Voci cantanti. 😊"),
    ("come nel progetto FTIR [project] carlegid-ftir-tumor-segmentation-project), e poi",
     "come nel progetto FTIR), e poi"),
    ("Ti piace disegnare (user-hobbies) e scrivere.", "Ti piace disegnare e scrivere."),
    ("Lo so dal tuo profilo [about the user] [memory, saved 2026-10-14, unconfirmed].", "Lo so dal tuo profilo."),
    ("Come in [[user-hobbies]], ami creare.", "Come in, ami creare."),
    ("Come in `user-hobbies`: ami creare.", "Come in: ami creare."),
])
def test_exact_names_and_labels_are_removed(text, expected):
    assert answer_names.clean(text, NAMES, LABELS) == expected


@pytest.mark.parametrize("text", [
    "Secondo la fonte [1] e la [2], piove.",
    "Vedi [la guida](https://example.org/user-hobbies) per i dettagli.",
    "- [x] fatto\n- [ ] da fare",
    "```\nname = 'user-hobbies'\n```",
    "Il file /data/user-hobbies/notes.txt esiste.",
    "Scrivimi una e-mail domani.",
    "Bonjour ! Ça va ?",
    "Nothing to remove here.",
])
def test_everything_else_stays_byte_identical(text):
    assert answer_names.clean(text, NAMES, LABELS) == text


def _loop(on=True, coding=False, plan=False, depth=0):
    emitted = []

    async def emit(event):
        emitted.append(event)

    settings = types.SimpleNamespace(memory=types.SimpleNamespace(strip_names=on))
    loop = types.SimpleNamespace(
        _services=types.SimpleNamespace(settings=settings), _stable_prompt=f"## Long-term memory index\n{INDEX}",
        _turn_note=NOTE, _trace=None,
        _config=types.SimpleNamespace(stream_to_user=True, coding=coding, model=types.SimpleNamespace(name="m")),
        _ctx=types.SimpleNamespace(emit=emit, plan_mode=plan, delegation_depth=depth))
    return loop, emitted


@pytest.mark.parametrize("options", [{"on": False}, {"coding": True}, {"plan": True}, {"depth": 1}])
def test_the_hook_changes_nothing_off_or_outside_a_personal_turn(options):
    loop, emitted = _loop(**options)
    turn = types.SimpleNamespace(content="Voci cantanti [user-hobbies].")
    assert asyncio.run(answer_names.review(loop, turn, "m1")) == "m1"
    assert turn.content == "Voci cantanti [user-hobbies]." and not emitted


def test_the_hook_withdraws_and_streams_the_clean_answer():
    loop, emitted = _loop()
    turn = types.SimpleNamespace(content="Voci cantanti [user-hobbies].")
    message_id = asyncio.run(answer_names.review(loop, turn, "m1"))
    assert message_id != "m1" and turn.content == "Voci cantanti."
    assert [event.type for event in emitted] == ["message_withdrawn", "message_end", "message_start", "token"]
    clean = types.SimpleNamespace(content="Nessun nome qui [1].")
    assert asyncio.run(answer_names.review(loop, clean, "m2")) == "m2" and len(emitted) == 4


def test_the_prompt_rule_follows_the_setting():
    memory = {"name": "user-hobbies", "type": "user", "content": "The user draws.", "updated_at": "2026-10-14"}
    base = dict(model_name="m", model_has_vision=False, model_has_tools=True, workspace=None, computer_access=True,
                relevant_memories=[memory], memory_index=INDEX)
    before = build_orchestrator_prompt(PromptContext(**base))
    assert MEMORY_NAMES_RULE not in before.stable and MEMORY_NAMES_RULE not in before.dynamic
    after = build_orchestrator_prompt(PromptContext(**base, memory_names_rule=True))
    assert f"## Long-term memory index\n{MEMORY_NAMES_RULE}\n- [user]" in after.stable
    assert f"## Memories relevant to this request\n{MEMORY_NAMES_RULE}\n### user-hobbies" in after.dynamic
    assert after.stable.replace(f"{MEMORY_NAMES_RULE}\n", "") == before.stable
    assert after.dynamic.replace(f"{MEMORY_NAMES_RULE}\n", "") == before.dynamic


def test_settings_default_off(services):
    assert services.settings.memory.names_rule is False and services.settings.memory.strip_names is False
