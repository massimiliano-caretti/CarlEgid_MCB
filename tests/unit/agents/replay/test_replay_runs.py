"""
Redo the same request and compare (SG-4), through the real ChatRunner with a scripted model and fake tools:

  engine/agents/replay/turn_source.py        the turn, its request, model, options and permission outcomes
  engine/agents/replay/replay_run.py         the replay as a normal chat turn in a new chat, its record and card
  engine/agents/replay/permission_policy.py  ask / same as the original turn / irreversible refused
  engine/agents/replay/suite.py              pinned cases, a suite run, a regression and the metric
  engine/api/routes/chat/replay.py           only the user's own chats
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.replay import permission_policy as policy
from engine.agents.replay import replay_run, suite
from engine.agents.replay.records import ReplayFiles, read_lines
from engine.agents.replay.snapshot import snapshot
from engine.agents.replay.turn_source import ReplaySource, find_turn, source_of, turn_store
from engine.agents.runs.task_store.common import action_signature
from engine.api.routes.chat import replay as routes
from engine.security.auth.access_policy import Access
from engine.tools.framework.base import Tool, ToolResult
from tests.unit.agents.review.test_task_state_and_runs import MODEL, call_chunk, drain, final_chunk, offline


class EchoTool(Tool):
    """A read-only tool: it never asks."""
    name = "echo_note"
    description = "Repeats a note"
    read_only = True
    input_schema = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}

    def __init__(self):
        self.calls = []

    async def run(self, arguments, context):
        self.calls.append(dict(arguments))
        return ToolResult(output=f"note: {arguments.get('text')}")


class DeployTool(EchoTool):
    """A tool with side effects: it asks (policy "ask")."""
    name = "deploy"
    description = "Deploys the app"
    read_only = False
    input_schema = {"type": "object", "properties": {"target": {"type": "string"}}, "required": []}


class MailTool(DeployTool):
    """An outward tool (EXTERNAL_TOOLS): irreversible."""
    name = "send_email"
    description = "Sends an e-mail"
    input_schema = {"type": "object", "properties": {"to": {"type": "string"}}, "required": []}


def ask(message: str, conversation_id=None, **extra) -> ChatTurnRequest:
    return ChatTurnRequest(conversation_id=conversation_id, message=message, model=MODEL, language="en", effort="fast",
                           **extra)


async def original_turn(runner, services, message, **extra):
    """One turn of the person's chat: (chat id, request message id, the found turn)."""
    events = await drain(runner.stream_turn(ask(message, **extra)))
    await asyncio.sleep(0)
    assert not [e for e in events if e["type"] == "error"], events
    conversation_id = events[0]["conversation"]["id"]
    request = next(m for m in services.conversations.list_messages(conversation_id) if m["role"] == "user")
    return conversation_id, request["id"], find_turn(services, conversation_id, request["id"], None,
                                                     turn_store(services))


async def replay(services, runner, found, **options):
    record, task = replay_run.start(services, runner, source_of(found), snapshot(found),
                                    replay_run.ReplayOptions(**options), None, user_id=None)
    assert record["status"] == replay_run.RUNNING
    return await task


def dimension(record, name):
    return next(d for d in record["comparison"]["dimensions"] if d["dimension"] == name)


# --------------------------------------------------------------------------- #
# A text turn and a tool turn
# --------------------------------------------------------------------------- #

def test_a_text_turn_runs_again_in_a_new_chat_through_the_chat_runner(services):
    scripted = offline(services, [[final_chunk("Paris is the capital of France.")],
                                  [final_chunk("Paris is the capital of France.")],
                                  [final_chunk("Lyon is second.")]], tools=[])
    runner = ChatRunner(services)

    async def scenario():
        cid, mid, found = await original_turn(runner, services, "What is the capital of France?")
        services.conversations.update_conversation(cid, title="Capitals")
        found = find_turn(services, cid, mid, None, turn_store(services))
        done = await replay(services, runner, found)
        # The new chat answers a second turn normally (the card is never part of the model's context)
        await drain(runner.stream_turn(ask("And the second city?", conversation_id=done["conversation_id"])))
        await asyncio.sleep(0)
        return cid, done

    cid, done = asyncio.run(scenario())
    assert done["status"] == replay_run.DONE, done["errors"]
    new_chat = services.conversations.get_conversation(done["conversation_id"])
    assert done["conversation_id"] != cid and new_chat["title"] == "↻ Capitals" and new_chat["model"] == MODEL
    messages = services.conversations.list_messages(done["conversation_id"])
    assert messages[0]["role"] == "user" and messages[0]["content"] == "What is the capital of France?"
    # The same request reached the model again, as a chat turn
    assert "] What is the capital of France?\n" in [m["content"] for m in scripted.calls[1] if m["role"] == "user"][-1]
    assert done["comparison"]["verdict"] == "same" and dimension(done, "answer")["verdict"] == "same"
    assert dimension(done, "status")["verdict"] == "same"
    assert done["before"]["answer"] == done["after"]["answer"] == "Paris is the capital of France."
    # The record is the user's, the card is on the new answer
    assert ReplayFiles(services.settings.paths.data_dir, None).read_run(done["id"])["status"] == "done"
    assert ReplayFiles(services.settings.paths.data_dir, "someone-else").read_run(done["id"]) is None
    answer = next(m for m in messages if m["id"] == done["after"]["answer_id"])
    card = next(a for a in answer["attachments"] if a.get("kind") == replay_run.CARD_KIND)
    assert card["replay_id"] == done["id"] and card["source_conversation_id"] == cid
    assert messages[-1]["role"] == "assistant" and messages[-1]["content"] == "Lyon is second."


def test_a_tool_turn_reissues_the_same_call_and_compares_the_tools(services):
    echo = EchoTool()
    services.permissions.set_policy("echo_note", "auto")
    offline(services, [[call_chunk("echo_note", {"text": "hi"})], [final_chunk("The note says hi.")],
                       [call_chunk("echo_note", {"text": "hi"})], [final_chunk("The note says hi.")]], tools=[echo])
    runner = ChatRunner(services)

    async def scenario():
        _, _, found = await original_turn(runner, services, "Read the note")
        return found, await replay(services, runner, found)

    found, done = asyncio.run(scenario())
    assert echo.calls == [{"text": "hi"}, {"text": "hi"}]
    assert done["status"] == "done", done["errors"]
    tools = dimension(done, "tools")
    assert tools["verdict"] == "same" and tools["before"] == tools["after"] == 1
    assert [t["signature"] for t in done["before"]["tools"]] == [t["signature"] for t in done["after"]["tools"]] \
        == [action_signature("echo_note", {"text": "hi"})]
    assert source_of(found).allowed == [action_signature("echo_note", {"text": "hi"})]


# --------------------------------------------------------------------------- #
# Permission policies
# --------------------------------------------------------------------------- #

def test_same_as_original_reapplies_the_recorded_outcome_and_refuses_anything_new(services):
    deploy = DeployTool()
    offline(services, [[call_chunk("deploy", {"target": "staging"})], [final_chunk("Deployed to staging.")],
                       [call_chunk("deploy", {"target": "staging"})], [final_chunk("Deployed to staging.")],
                       [call_chunk("deploy", {"target": "prod"})], [final_chunk("I could not deploy.")]],
            tools=[deploy])
    runner = ChatRunner(services)

    async def scenario():
        # The person's turn ran with full access: the task store recorded the deploy as allowed
        _, _, found = await original_turn(runner, services, "Deploy the app", full_access=True)
        same = await replay(services, runner, found, policy=policy.SAME_AS_ORIGINAL, judge=False)
        new = await replay(services, runner, found, policy=policy.SAME_AS_ORIGINAL, judge=False)
        return same, new

    same, new = asyncio.run(scenario())
    assert deploy.calls == [{"target": "staging"}, {"target": "staging"}]          # prod never ran
    assert same["permissions"] == [{"tool": "deploy", "decision": "allow_once", "reason": policy.REAPPLIED,
                                    "irreversible": ""}]
    assert new["permissions"] == [{"tool": "deploy", "decision": "deny", "reason": policy.NEW_DENIED,
                                   "irreversible": ""}]
    assert dimension(same, "tools")["verdict"] == "same"
    assert dimension(new, "tools")["verdict"] == "worse" and new["comparison"]["verdict"] == "worse"


def test_ask_leaves_the_dialog_to_the_person(services):
    deploy = DeployTool()
    offline(services, [[call_chunk("deploy", {"target": "staging"})], [final_chunk("Deployed.")]], tools=[deploy])
    runner = ChatRunner(services)
    source = ReplaySource(request="Deploy the app", model=MODEL, recorded_options=False)
    before = {"answer": "Deployed.", "status": "finished"}

    async def person(conversation_id):
        while not services.permissions.waiting(conversation_id):
            await asyncio.sleep(0.01)
        pending = services.permissions.waiting(conversation_id)[0]
        services.permissions.resolve(pending.request_id, "allow_once")

    async def scenario():
        record, task = replay_run.start(services, runner, source, before, replay_run.ReplayOptions(judge=False),
                                        user_id=None)
        await asyncio.wait_for(person(record["conversation_id"]), timeout=20)
        return await task

    done = asyncio.run(scenario())
    assert deploy.calls == [{"target": "staging"}]
    assert done["permissions"] == [{"tool": "deploy", "decision": "", "reason": policy.LEFT_TO_PERSON,
                                    "irreversible": ""}]
    assert "options_unknown" in done["notes"]


def test_an_irreversible_action_is_refused_unless_allowed_for_that_replay(services):
    mail = MailTool()
    arguments = {"to": "team@example.org"}
    offline(services, [[call_chunk("send_email", arguments)], [final_chunk("I did not send it.")],
                       [call_chunk("send_email", arguments)], [final_chunk("Sent.")]], tools=[mail])
    runner = ChatRunner(services)
    # The original turn sent it: even "same as the original turn" never sends it again by itself
    source = ReplaySource(request="Mail the report to the team", model=MODEL,
                          allowed=[action_signature("send_email", arguments)])

    async def scenario():
        runs = []
        for allow in (False, True):
            _, task = replay_run.start(services, runner, source, {"answer": "Sent."}, replay_run.ReplayOptions(
                policy=policy.SAME_AS_ORIGINAL, allow_irreversible=allow, judge=False), user_id=None)
            runs.append(await task)
        return runs

    refused, allowed = asyncio.run(scenario())
    assert refused["permissions"] == [{"tool": "send_email", "decision": "deny", "reason": policy.IRREVERSIBLE_REFUSED,
                                       "irreversible": "outward"}]
    assert allowed["permissions"][0]["reason"] == policy.REAPPLIED
    assert mail.calls == [arguments]                                                # only the allowed replay sent


# --------------------------------------------------------------------------- #
# Only the user's own turns
# --------------------------------------------------------------------------- #

def test_another_users_turn_is_refused(services):
    runner = ChatRunner(services)
    chat = services.conversations.create_conversation(model=MODEL, user_id="u-owner-of-the-chat")
    message = services.conversations.add_message(chat["id"], "user", "A private request")
    other = Access(user={"id": "u-other", "display_name": "Other", "role": "user"}, local=True)
    assert find_turn(services, chat["id"], message["id"], "u-other") is None
    assert find_turn(services, chat["id"], message["id"], "u-owner-of-the-chat") is not None
    assert suite.pin(services, chat["id"], message["id"], "u-other") is None

    async def scenario():
        with pytest.raises(HTTPException) as refused:
            await routes.replay_turn(chat["id"], message["id"], routes.ReplayBody(), access=other, runner=runner,
                                     services=services)
        with pytest.raises(HTTPException) as unpinned:
            await routes.pin_turn(chat["id"], message["id"], routes.PinBody(), access=other, services=services)
        return refused.value, unpinned.value

    refused, unpinned = asyncio.run(scenario())
    assert refused.status_code == unpinned.status_code == 404
    assert len(services.conversations.list_conversations(user_id="u-other")) == 0     # no chat was made


# --------------------------------------------------------------------------- #
# The regression suite
# --------------------------------------------------------------------------- #

def test_pinned_cases_run_as_a_suite_and_a_regression_is_detected(services):
    offline(services, [[final_chunk("Rome.")], [final_chunk("Four.")],
                       [final_chunk("Rome.")], [final_chunk("Four.")],              # suite run 1: both the same
                       [final_chunk("Rome.")], [final_chunk("Five, I think.")]],    # suite run 2: the second worse
            tools=[])
    runner = ChatRunner(services)
    verdicts = []

    async def judge(model, request, before, after):
        verdicts.append((model, request, before, after))
        return {"verdict": "worse", "model": model, "votes": [], "reason": "the second answer is wrong"}

    async def scenario():
        cases = []
        for question in ("Capital of Italy?", "Two plus two?"):
            cid, mid, _ = await original_turn(runner, services, question)
            cases.append(suite.pin(services, cid, mid, None, note="conquered"))
        runs = []
        for _ in range(2):
            state = suite.begin(services, None, suite.default_options())
            assert suite.begin(services, None, suite.default_options()) is None      # one run at a time
            runs.append(await suite.run(services, runner, state, suite.default_options(), judge))
        return cases, runs

    cases, (first, second) = asyncio.run(scenario())
    files = ReplayFiles(services.settings.paths.data_dir, None)
    assert [c["id"] for c in suite.cases(files)] == [c["id"] for c in cases]
    assert cases[0]["title"] == "Capital of Italy?" and cases[0]["baseline"]["answer"] == "Rome."
    assert first["status"] == "done" and first["report"]["verified"] == 2 and first["report"]["regressions"] == []
    report = second["report"]
    assert report["cases"] == 2 and report["passed"] == 1 and report["verified"] == 1
    assert report["regressions"] == [cases[1]["id"]] and report["worse"] == [cases[1]["id"]]
    assert report["verified_per_hour"] is not None and report["verified_per_hour"] > 0
    assert verdicts == [(MODEL, "Two plus two?", "Four.", "Five, I think.")]        # judged only where code could not
    worse = next(r for r in read_lines(files.results_file) if r["suite_run"] == second["id"] and not r["passed"])
    assert worse["dimensions"]["answer"] == "worse" and worse["regression"]
    assert ReplayFiles(services.settings.paths.data_dir, None).read_suite(second["id"])["report"] == report
    # Pinning the same turn again replaces its case; unpinning removes it
    again = suite.pin(services, cases[0]["source"]["conversation_id"], cases[0]["source"]["message_id"], None,
                      expect="same")
    assert len(suite.cases(files)) == 2 and suite.cases(files)[-1]["id"] == again["id"]
    assert suite.unpin(files, again["id"]) and len(suite.cases(files)) == 1


def test_routes_run_a_replay_and_list_cases(services):
    offline(services, [[final_chunk("Bonjour.")], [final_chunk("Bonjour.")]], tools=[])
    runner = ChatRunner(services)
    me = Access(user=None, local=True)

    async def scenario():
        cid, mid, _ = await original_turn(runner, services, "Say hello in French")
        done = await routes.replay_turn(cid, mid, routes.ReplayBody(wait=True, judge=False), access=me, runner=runner,
                                        services=services)
        listed = await routes.pin_turn(cid, mid, routes.PinBody(expect="same"), access=me, services=services)
        read = await routes.replay_record(done["id"], access=me, services=services)
        return done, listed, read

    done, listed, read = asyncio.run(scenario())
    assert done["status"] == "done" and read["id"] == done["id"]
    assert [case["expect"] for case in listed["cases"]] == ["same"] and listed["last"] == {}
    assert routes.ReplayBody().policy == "ask"
    assert routes.SuiteBody().policy == "same_as_original"
