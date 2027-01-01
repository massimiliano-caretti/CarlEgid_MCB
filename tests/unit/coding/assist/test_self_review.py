"""
Self-review note at the end of a coding turn (engine/coding/assist/self_review.py, wired in loop_hooks.turn_end_gate):
the policy (auto | on | off, never in lean or fast turns, standard+ and more than N changed lines for auto), the note
text and the duplicate-helper names, then the agent loop with a fake model: the note appears once, the model's
"reviewed, nothing to change" ends the turn, edits after the note bring no second note, small diffs and light
verification get none. Two chats through the real ChatRunner: with the setting off the requests are byte-identical to
a loop without the hook. Fake model clients only (no Ollama, no GPU).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

from engine.coding.assist import self_review
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import Tool, ToolContext, ToolResult

REVIEW_HEADER = "[Self-review before your final answer]"
BIG = "".join(f"def f{i}(x):\n    return x + {i}\n\n\n" for i in range(12))        # 48 lines
SMALL = "def f0(x):\n    return x\n"
QUIET_ASSISTS = ["api_card", "signature_watch", "dependency_card", "constraints", "deprecations", "auto_format",
                 "probes", "next_step", "recap", "repetition_guard", "escalation"]


# --------------------------------------------------------------------------- #
# Policy, counting and the note
# --------------------------------------------------------------------------- #

def test_mode_and_due():
    due = self_review.due
    assert self_review.mode({"self_review": "auto"}) == "auto"
    assert self_review.mode({"self_review": True}) == "on" and self_review.mode({"self_review": False}) == "off"
    assert self_review.mode({"self_review": "weird"}) == "auto" and self_review.mode(None) == "auto"
    auto = {"self_review": "auto", "self_review_min_lines": 30}
    assert due(auto, "normal", "standard", 31) and due(auto, "deep", "thorough", 100)
    assert not due(auto, "normal", "standard", 30)                   # not over the threshold
    assert not due(auto, "normal", "light", 100) and not due(auto, "normal", "off", 100)
    assert not due(auto, "fast", "standard", 100)                    # never with fast effort
    assert not due(auto, "normal", "standard", 100, lean=True)       # never in a lean turn
    assert due({"self_review": "on"}, "normal", "light", 1) and not due({"self_review": "on"}, "fast", "standard", 100)
    assert not due({"self_review": "on"}, "normal", "standard", 0)   # nothing changed in the end
    assert not due({"self_review": "off"}, "normal", "thorough", 500)
    assert due({"self_review": "auto", "self_review_min_lines": 5}, "normal", "standard", 6)


def test_diff_line_count_and_capping(tmp_path):
    changed = tmp_path / "a.py"
    changed.write_text("x = 1\ny = 3\nz = 4\n")
    new = tmp_path / "b.py"
    new.write_text("a\nb\n")
    gone = tmp_path / "c.py"                                          # deleted in the turn
    changes = [(changed, "x = 1\ny = 2\n"), (new, None), (gone, "q\n"), (tmp_path / "missing_dir" / "d.py", None)]
    assert self_review.diff_line_count(changes) == 2 + 1 + 2 + 1 + 0  # y changed (1+1), z added, b new, c removed
    test_file = tmp_path / "test_a.py"                                # tests are not counted: source lines only
    test_file.write_text("def test_x():\n    assert True\n" * 30)
    assert self_review.diff_line_count([*changes, (test_file, None)]) == 6
    text, cut = self_review.capped("line1\nline2\nline3", budget=12)
    assert (text, cut) == ("line1\nline2", True) and self_review.capped("short") == ("short", False)


def test_duplicate_helpers_and_note_text():
    outputs = ["File edited.\n\n[Search before writing] new function `slug`: similar existing helpers: "
               "text.slugify (utils/text.py:12), make_slug (lib.py:40) — reuse instead of re-implementing?",
               "Tests passed", "[Search before writing]\n- new class `Cart`: similar existing classes: Basket "
               "(shop/basket.py:3) — reuse instead of re-implementing?\n- new function `slug`: similar existing "
               "helpers: text.slugify (utils/text.py:12) — reuse instead of re-implementing?"]
    found = self_review.duplicate_helpers(outputs)
    assert found == ["text.slugify (utils/text.py:12)", "make_slug (lib.py:40)", "Basket (shop/basket.py:3)"]
    assert self_review.duplicate_helpers(["nothing here"]) == []
    note = self_review.review_note("--- a/x.py\n+++ b/x.py\n+print(1)", found[:1], truncated=True)
    assert note.startswith(REVIEW_HEADER) and "+print(1)" in note and "[... diff cut]" in note
    assert "text.slugify (utils/text.py:12)" in note and "unrelated hunks" in note and "tests and documentation" in note
    assert note.rstrip().endswith('answer exactly "reviewed, nothing to change".')
    assert "search-before-writing notes" not in self_review.review_note("diff", [])


# --------------------------------------------------------------------------- #
# Agent loop with a fake model
# --------------------------------------------------------------------------- #

class ScriptedModel:
    """Steps follow the script, then "Done."; every request is kept for the assertions."""

    def __init__(self, scripts: list[dict]):
        self.scripts = list(scripts)
        self.calls: list[list[dict]] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(messages)
        chunk = self.scripts.pop(0) if self.scripts else {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def write(path: str, content: str) -> dict:
    return {"message": {"content": "", "tool_calls": [{"function": {"name": "write_file",
                                                                    "arguments": {"path": path, "content": content}}}]},
            "done": True}


def answer(text: str) -> dict:
    return {"message": {"content": text}, "done": True}


class WriteTool(Tool):
    """A write_file that records the original in the restore point of the turn (what the real edit tools do)."""
    name = "write_file"
    group = "code"

    async def run(self, arguments, context):
        path = Path(context.project_root) / arguments["path"]
        before = path.read_text() if path.exists() else None
        context.services.checkpoints.save_original(context.conversation_id, path,
                                                   before.encode("utf-8") if before is not None else None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(arguments["content"])
        result = ToolResult(f"File written: {arguments['path']} ({len(arguments['content'].splitlines())} lines)")
        result.edit_texts = (path, before, arguments["content"])
        return result


def run_turn(services, project, monkeypatch, scripts, *, request="Add the helpers to pkg/big.py",
             level="standard", effort="normal", lean=False, chat="chat-self-review", max_steps=8):
    """One coding turn of the agent loop: (final text, fake model, loop, statuses)."""
    from engine.agents.loop.agent_loop import AgentConfig, AgentLoop
    from engine.agents.prompts.prompts import PromptParts
    from engine.agents.runs.transcripts import EphemeralTranscript
    from engine.coding.assist.loop_hooks import start_turn

    monkeypatch.setattr("engine.coding.verification.loop_hooks.create_session", lambda loop: None)
    services.settings.agent.assist_off = list(QUIET_ASSISTS)
    services.settings.agent.coding_final_gate = "off"     # the model chain these tests are about (small: the gate)
    fake = ScriptedModel(scripts)
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat

    async def options_for(*args, **kwargs):
        return {"num_ctx": 8192}

    async def prompt():
        return PromptParts("You are a test agent.", "time: now")

    services.memory_planner.options_for = options_for
    statuses: list[str] = []

    async def emit(event):
        if event.type == "status":
            statuses.append(str(event.data["text"]))

    project.mkdir(parents=True, exist_ok=True)
    context = ToolContext(conversation_id=chat, model_name="m", services=services, emit=emit, project_root=project)
    context.verification_level = level
    context.effort = effort
    model = ModelInfo(name="qwen3:4b", capabilities=["tools"], context_length=8192, parameter_size="4.0B")
    services.checkpoints.begin(chat, request)
    loop = AgentLoop(services, AgentConfig(model=model, tools=[WriteTool()], max_steps=max_steps, coding=True,
                                           initial_analysis=False, lean=lean),
                     EphemeralTranscript(request, 32768), context, prompt)
    start_turn(loop, request)
    final = asyncio.run(loop.run())
    return final, fake, loop, statuses


def review_requests(fake: ScriptedModel) -> list[str]:
    """The requests whose last message is the self-review note."""
    return [str(m[-1]["content"]) for m in fake.calls if m and m[-1]["role"] == "user"
            and str(m[-1]["content"]).startswith(REVIEW_HEADER)]


def test_note_once_and_the_reviewed_answer_ends_the_turn(services, tmp_path, monkeypatch):
    final, fake, loop, statuses = run_turn(
        services, tmp_path / "proj", monkeypatch,
        [write("pkg/big.py", BIG), answer("Done: helpers added."), answer("reviewed, nothing to change")])
    assert len(fake.calls) == 3                                                 # write, answer, review -> end
    # The reply to the review is CarlEgid's, not the user's: the turn ends with the answer before the note
    assert final == "Done: helpers added."
    answers = [m["content"] for m in loop._transcript._messages if m["role"] == "assistant"]
    assert answers[-1] == "Done: helpers added."
    assert not any(m.get("content") == "reviewed, nothing to change" for m in loop._transcript._messages)
    notes = review_requests(fake)
    assert len(notes) == 1 and loop.assist.reviewed
    assert "+def f11(x):" in notes[0] and "leftover debugging code" in notes[0] and "pkg/big.py" in notes[0]
    assert notes[0].count(REVIEW_HEADER) == 1
    assert any("Self-review" in s for s in statuses)
    # The note is appended after the last message: the earlier messages of the request are unchanged (prompt cache)
    assert fake.calls[2][:len(fake.calls[1])] == fake.calls[1]


def test_edits_after_the_note_bring_no_second_note(services, tmp_path, monkeypatch):
    final, fake, loop, _ = run_turn(
        services, tmp_path / "proj", monkeypatch,
        [write("pkg/big.py", BIG), answer("Done."), write("pkg/big.py", BIG + "\n\ndef extra():\n    return 1\n"),
         answer("Done, extra added.")])
    assert final == "Done, extra added." and len(fake.calls) == 4
    assert len(review_requests(fake)) == 1


def test_small_diff_light_level_fast_effort_and_off_get_no_note(services, tmp_path, monkeypatch):
    final, fake, _, _ = run_turn(services, tmp_path / "small", monkeypatch, [write("pkg/big.py", SMALL), answer("Done.")])
    assert final == "Done." and len(fake.calls) == 2 and review_requests(fake) == []
    _, fake, _, _ = run_turn(services, tmp_path / "light", monkeypatch, [write("pkg/big.py", BIG), answer("Done.")],
                             level="light", chat="chat-light")
    assert len(fake.calls) == 2 and review_requests(fake) == []
    _, fake, _, _ = run_turn(services, tmp_path / "fast", monkeypatch, [write("pkg/big.py", BIG), answer("Done.")],
                             effort="fast", chat="chat-fast")
    assert len(fake.calls) == 2 and review_requests(fake) == []
    services.settings.agent.self_review = "off"
    _, fake, _, _ = run_turn(services, tmp_path / "off", monkeypatch, [write("pkg/big.py", BIG), answer("Done.")],
                             chat="chat-off")
    assert len(fake.calls) == 2 and review_requests(fake) == []


def test_on_reviews_a_light_turn_and_lean_turns_have_no_assists(services, tmp_path, monkeypatch):
    services.settings.agent.self_review = "on"
    final, fake, _, _ = run_turn(services, tmp_path / "on", monkeypatch,
                                 [write("pkg/big.py", SMALL), answer("Done."), answer("reviewed, nothing to change")],
                                 level="light", chat="chat-on")
    assert final == "Done." and len(review_requests(fake)) == 1
    _, fake, loop, _ = run_turn(services, tmp_path / "lean", monkeypatch, [write("pkg/big.py", BIG), answer("Done.")],
                                lean=True, chat="chat-lean")
    assert loop.assist is None and len(fake.calls) == 2 and review_requests(fake) == []


def test_duplicate_note_names_reach_the_checklist():
    note = self_review.review_note("diff", self_review.duplicate_helpers(
        ["[Search before writing] new function `slug`: similar existing helpers: slugify (utils.py:3) — reuse instead?"]))
    assert "found: slugify (utils.py:3)" in note


# --------------------------------------------------------------------------- #
# ChatRunner, multi-turn: off = byte-identical to a loop without the hook
# --------------------------------------------------------------------------- #

def chat_turns(services, project, runner, fake, messages, scripts):
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain

    conversation = services.conversations.create_conversation(model="m-small")
    services.conversations.update_conversation(conversation["id"], code_folder=str(project))
    services.permissions.set_full_access(conversation["id"], True)

    async def scenario():
        for message, script in zip(messages, scripts):
            fake.scripts = list(script)
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                           model="m-small", language="en", verification="off")))
        await asyncio.gather(*runner._background, return_exceptions=True)

    asyncio.run(scenario())
    return conversation["id"], list(fake.calls)


def test_chat_off_is_byte_identical_to_a_loop_without_the_hook(services, tmp_path, monkeypatch, frozen_clock):
    from engine.coding.assist import loop_hooks
    from tests.unit.agents.chat.test_workflow_examples import FIRST, fix_script, make_project, runner_with_small_model
    from tests.unit.agents.chat.test_workflow_examples import system_text
    from tests.unit.memory.test_coding_agent_skills import stable

    messages = (FIRST, "What did you change in calc.py?")
    scripts = (fix_script(), [answer("Only average() in calc.py.")])
    services.settings.agent.self_review = "off"
    services.settings.agent.unrelated_hunks_note = False
    project = make_project(tmp_path / "off")
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    off_id, off = chat_turns(services, project, runner, fake, messages, scripts)
    assert off and not any(REVIEW_HEADER in system_text(m) for m in off)

    async def no_review(loop, session, notes):
        return False

    async def no_scope(loop, session, changes):
        return []

    monkeypatch.setattr(loop_hooks, "_self_review", no_review)
    monkeypatch.setattr(loop_hooks, "_scope_notes", no_scope)
    project2 = make_project(tmp_path / "plain")
    runner2, fake2, _ = runner_with_small_model(services, project2, enabled=False)
    plain_id, plain = chat_turns(services, project2, runner2, fake2, messages, scripts)
    ids = (off_id, plain_id, str(project), str(project2))
    assert len(off) == len(plain) >= 6
    assert [stable(system_text(m), *ids) for m in off] == [stable(system_text(m), *ids) for m in plain]


def test_the_reviewed_reply_is_recognised_loosely_and_only_after_a_note():
    assert self_review.REVIEWED_REPLY.match("Reviewed, nothing to change.")
    assert self_review.REVIEWED_REPLY.match("  reviewed - nothing to change ")
    assert not self_review.REVIEWED_REPLY.match("reviewed, nothing to change, but the tests fail")

    class Transcript:
        def __init__(self):
            self.dropped = []

        def drop_last_assistant(self, message_id):
            self.dropped.append(message_id)
            return True

    loop = SimpleNamespace(assist=SimpleNamespace(answer_before_review=None), _config=SimpleNamespace(),
                           _transcript=Transcript(), _last_answer_text="")
    assert asyncio.run(self_review.reviewed_reply(loop, "reviewed, nothing to change", "m2")) == \
        "reviewed, nothing to change"                                        # no note was given: unchanged
    loop.assist.answer_before_review = "Server started on http://127.0.0.1:8080."
    assert asyncio.run(self_review.reviewed_reply(loop, "Fixed the import.", "m2")) == "Fixed the import."
    assert asyncio.run(self_review.reviewed_reply(loop, "reviewed, nothing to change", "m2")) == \
        "Server started on http://127.0.0.1:8080."
    assert loop._transcript.dropped == ["m2"] and loop.assist.answer_before_review is None


def test_the_persistent_transcript_drops_only_its_last_assistant_row():
    from engine.agents.runs.transcripts import PersistentTranscript

    rows = [{"id": "u1", "role": "user"}, {"id": "a1", "role": "assistant"}, {"id": "a2", "role": "assistant"}]
    deleted = []
    conversations = SimpleNamespace(list_messages=lambda cid: list(rows),
                                    delete_messages_from=lambda cid, mid: deleted.append(mid) or 3)
    transcript = PersistentTranscript.__new__(PersistentTranscript)
    transcript._services, transcript._conversation_id = SimpleNamespace(conversations=conversations), "c"
    assert not transcript.drop_last_assistant("a1") and deleted == []        # not the last message: kept
    assert transcript.drop_last_assistant("a2") and deleted == ["a2"]
