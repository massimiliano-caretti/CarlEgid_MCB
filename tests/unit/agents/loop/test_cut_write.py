"""
A write_file cut at the output limit is kept and continued (agent.cut_write_resume, engine/agents/loop/cut_write.py),
through the real agent loop, tools, guards and permissions, with a scripted model server. One test for each way it
could go wrong: half a file over a good one, half a test file, the seam, a cut escape, a cut path, two calls in one
answer, the whole file sent again, a turn that ends first, a file changed in between, permissions, cut edits.

The llama-server answers go through its real StreamMapper; the Ollama ones have the shape read in its source (0.40.25:
an empty final chunk, the text only in "logprobs"). No model, no server.
"""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from engine.agents.loop import cut_write
from engine.llm.backends.llamacpp.openai_bridge import StreamMapper
from tests.unit.agents.loop.test_tool_dialect_loop import make_loop

LIMIT = 900
HEAD = ("\"\"\"Prices.\"\"\"\n\nimport math\n\n\ndef net(price, rate):\n    if rate < 0:\n        raise ValueError(rate)\n"
        "    return price * (1 - rate)\n\n\ndef gross(price, vat):\n    if vat < 0:\n        raise ValueError(vat)\n"
        "    return price * (1 + vat)\n")
TAIL = "\n\ndef rounded(price):\n    return math.floor(price * 100) / 100\n"
WHOLE = HEAD + TAIL
CUT = HEAD + "\n\ndef rounded(price):\n    return math.fl"
LAST = "    return price * (1 + vat)"
ANALYSIS = [{"message": {"content": "Goal: write the module. Plan: one file."}, "done": True, "done_reason": "stop"}]
DONE = [{"message": {"content": "All finished."}, "done": True, "done_reason": "stop"}]


def llama(*calls, reason="length", content=""):
    """llama-server's stream of an answer: each call is (name, raw arguments text)."""
    mapper, chunks = StreamMapper("m"), []
    if content:
        chunks += mapper.feed({"choices": [{"delta": {"content": content}}]})
    for index, (name, raw) in enumerate(calls):
        chunks += mapper.feed({"choices": [{"delta": {"tool_calls": [{"index": index, "function": {
            "name": name, "arguments": ""}}]}}]})
        for at in range(0, len(raw), 7):
            chunks += mapper.feed({"choices": [{"delta": {"tool_calls": [{"index": index, "function": {
                "arguments": raw[at:at + 7]}}]}}]})
    chunks += mapper.feed({"choices": [{"delta": {}, "finish_reason": reason}], "usage": {"completion_tokens": LIMIT}})
    return [*chunks, mapper.final()]


def cut(path, content, keep=None):
    """A write_file whose arguments stop inside the content."""
    raw = json.dumps({"path": path, "content": content})
    return llama(("write_file", raw[:-2] if keep is None else raw[:keep]))


def ollama(raw):
    """Ollama 0.40.25: the parser holds the call back, each token's text only in logprobs, nothing in the last chunk."""
    pieces = [raw[at:at + 5] for at in range(0, len(raw), 5)]
    return [*({"message": {"content": ""}, "logprobs": [{"token": piece, "logprob": -0.1}], "done": False}
              for piece in pieces),
            {"message": {"content": ""}, "done": True, "done_reason": "length", "eval_count": LIMIT}]


def call(name, **arguments):
    return llama((name, json.dumps(arguments)), reason="tool_calls")


class Server:
    def __init__(self, answers):
        self.answers, self.requests = answers, []
        self.gpu, self.loaded = SimpleNamespace(generation_busy=False), {}

    async def chat_stream(self, model, messages, tools=None, think=None, options=None):
        self.requests.append({"messages": [dict(message) for message in messages], "options": dict(options or {})})
        self.loaded[model] = (options or {}).get("num_ctx", 8192)
        answer = self.answers[min(len(self.requests), len(self.answers)) - 1]
        for chunk in answer() if callable(answer) else answer:
            yield {"prompt_eval_count": 0, **chunk} if chunk.get("done") else chunk

    async def chat(self, model, messages, tools=None, think=None, options=None):
        return {"content": ""}

    async def list_running(self):
        return [{"name": name, "model": name, "context_length": size} for name, size in self.loaded.items()]


@pytest.fixture()
def turn(services, tmp_path, monkeypatch):
    """turn(answers, ...) runs one coding turn; .text(name) is a file on disk (None = not there)."""
    root = tmp_path / "proj"
    root.mkdir()

    real = services.permissions.request

    async def no_dialog(conversation_id, tool_name, arguments, summary, emit, **options):
        async def shown(event):                                         # nobody is there to answer
            assert event.type != "permission_request", f"a dialog for {tool_name}: {event.data}"
        return await real(conversation_id, tool_name, arguments, summary, shown, **options)

    monkeypatch.setattr(services.permissions, "request", no_dialog)

    def go(*answers, mode="on", auto=("write_file", "edit_file"), plan=False, full=False, computer=True, dialect="carlegid", **settings):
        loop, _, conversation = make_loop(services, root, [], dialect=dialect,
                                          tools=["read_file", "write_file", "edit_file"])
        services.settings.agent.cut_write_resume = mode
        for name, value in settings.items():
            setattr(services.settings.agent, name, value)
        for name in auto:
            services.permissions.set_policy(name, "auto")
        services.permissions.set_full_access(conversation, full)
        loop._ctx.plan_mode, loop._ctx.computer_access = plan, computer
        loop._config.options = {**(loop._config.options or {}), "num_predict": LIMIT}
        server = services.ollama = services.memory_planner._ollama = Server([ANALYSIS, *answers, DONE])
        final = asyncio.run(asyncio.wait_for(loop.run(), 60))
        said = [m for m in server.requests[-1]["messages"] if m["role"] == "tool"]
        return SimpleNamespace(loop=loop, final=final, server=server, results=[m["content"] for m in said],
                               steps=len(server.requests))

    go.root = root
    go.text = lambda name: (root / name).read_text(encoding="utf-8") if (root / name).exists() else None
    return go


# --------------------------------------------------------------------------- #
# The way it is meant to go
# --------------------------------------------------------------------------- #

def test_the_kept_part_and_the_rest_make_the_file(turn):
    seen = []

    def rest():
        seen.append(turn.text("prices.py"))                             # nothing on disk between the two steps
        return call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL)

    done = turn(cut("prices.py", CUT), rest)
    assert seen == [None] and turn.text("prices.py") == WHOLE
    note = done.results[0]
    assert "NOT written" in note and "first 15 lines are kept" in note and f":\n{LAST}\n" in note
    written = next(m for m in done.server.requests[2]["messages"] if m.get("tool_calls"))
    assert written["tool_calls"][0]["function"]["arguments"] == {"path": "prices.py", "content": HEAD}   # what it wrote
    assert done.final == "All finished."


def test_ollama_gives_the_text_with_the_log_probabilities(turn):
    raw = f"I write it.\n<tool_call>\n<function=write_file>\n<parameter=path>\nprices.py\n</parameter>\n<parameter=content>\n{CUT}"
    done = turn(ollama(raw), call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL))
    assert done.server.requests[1]["options"]["call_text"] is True
    assert turn.text("prices.py") == WHOLE


def test_a_call_written_in_the_visible_text_is_kept_and_not_shown(turn):
    raw = f"I write it.\n<tool_call>\n<function=write_file>\n<parameter=path>\nprices.py\n</parameter>\n<parameter=content>\n{CUT}"
    chunks = [{"message": {"content": raw}, "done": False},
              {"message": {"content": ""}, "done": True, "done_reason": "length", "eval_count": LIMIT}]
    done = turn(chunks, call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL))
    assert turn.text("prices.py") == WHOLE
    assistant = [m["content"] for m in done.server.requests[2]["messages"] if m["role"] == "assistant"]
    assert "I write it." in assistant and not any("<function=" in text for text in assistant)


def test_a_tool_dialect_reads_its_own_names(turn):
    """The pi dialect's "write" and "edit" (engine/agents/loop/dialect_hooks.py) are the same two tools."""
    raw = json.dumps({"path": "prices.py", "content": CUT})[:-2]
    done = turn(llama(("write", raw)), call("edit", path="prices.py", edits=[
        {"oldText": LAST, "newText": LAST + "\n" + TAIL}]), dialect="pi")
    assert turn.text("prices.py") == WHOLE and "write_file" not in done.results[0]


def test_every_write_has_its_restore_point(turn, monkeypatch):
    from engine.coding.workspace import checkpoints

    saved, real = [], checkpoints.record_before_change
    monkeypatch.setattr(checkpoints, "record_before_change", lambda context, path, original, *rest: (
        saved.append((path.name, original)), real(context, path, original, *rest))[1])
    (turn.root / "prices.py").write_text("def net(price):\n    return price\n", encoding="utf-8")
    turn(call("read_file", path="prices.py"), cut("prices.py", CUT), cut("other.py", CUT),
         call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL),
         call("edit_file", path="other.py", old_text=LAST, new_text=LAST + "\n" + TAIL))
    assert [name for name, _ in saved] == ["prices.py", "other.py"]        # one each, and none for the cut calls
    assert "return price" in str(saved[0][1]) and saved[1][1] is None


def test_off_changes_nothing(turn):
    from engine.agents.loop.common import TRUNCATED_CALL_NOTE

    done = turn(cut("prices.py", CUT), mode="off")
    assert done.results == [TRUNCATED_CALL_NOTE] and "call_text" not in done.server.requests[1]["options"]
    assert turn.text("prices.py") is None and done.final == "All finished."


def test_ollama_without_the_text_goes_the_old_way(turn):
    done = turn([{"message": {"content": "I write it."}, "done": True, "done_reason": "length", "eval_count": LIMIT}])
    assert done.results == [] and turn.text("prices.py") is None and done.final == "All finished."


# --------------------------------------------------------------------------- #
# The ways it could go wrong
# --------------------------------------------------------------------------- #

def test_half_a_file_never_replaces_a_good_one(turn):
    good = WHOLE + "\n\ndef discount(price):\n    return price / 2\n"
    (turn.root / "prices.py").write_text(good, encoding="utf-8")
    seen = []

    def part():
        seen.append(turn.text("prices.py"))
        return call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL)

    done = turn(call("read_file", path="prices.py"), cut("prices.py", CUT), part)
    assert seen == [good] and turn.text("prices.py") == good             # `discount` is still missing: refused
    assert "the file on disk is unchanged" in done.results[1]
    assert "still lacks what the file defines: discount" in done.results[2]
    assert "prices.py" in done.final and "not written yet" in done.final


def test_an_existing_file_is_replaced_when_the_new_one_is_whole(turn):
    (turn.root / "prices.py").write_text("def net(price):\n    return price\n\n\ndef rounded(p):\n    return p\n",
                                         encoding="utf-8")
    turn(call("read_file", path="prices.py"), cut("prices.py", CUT),
         call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL))
    assert turn.text("prices.py") == WHOLE


def test_half_a_test_file_is_not_on_disk_so_it_cannot_pass(turn):
    tests = "import prices\n\n\n" + "\n\n".join(
        f"def test_net_{n}():\n    assert prices.net({n}, 0) == {n}\n" for n in range(6))
    done = turn(cut("test_prices.py", tests + "\n\ndef test_the_hard_one():\n    assert pri"))
    assert not list(turn.root.rglob("test_*.py"))
    assert "test_prices.py" in done.final and "not written yet" in done.final


@pytest.mark.parametrize("new_text", [
    LAST + "\n" + TAIL,                                                   # as asked
    "\n".join(HEAD.splitlines()[-5:]) + "\n" + TAIL,                      # more lines repeated than old_text
    TAIL,                                                                 # nothing repeated
])
def test_no_line_is_doubled_or_lost_at_the_seam(turn, new_text):
    done = turn(cut("prices.py", CUT), call("edit_file", path="prices.py", old_text=LAST, new_text=new_text))
    assert turn.text("prices.py").replace("\n\n\n", "\n\n") == WHOLE.replace("\n\n\n", "\n\n")
    assert "where the two parts join" in done.results[1]


@pytest.mark.parametrize("end", ["\\", "\\u", "\\u00", "\\ud83d", "\\ud83d\\ude"])
def test_an_escape_cut_in_half_leaves_no_trace(turn, end):
    raw = json.dumps({"path": "prices.py", "content": HEAD + "\n\nEURO = 'x"})[:-2] + end
    done = turn(llama(("write_file", raw)))
    kept = done.server.requests[2]["messages"][-2]["tool_calls"][0]["function"]["arguments"]["content"]
    assert kept == HEAD


def test_a_path_cut_in_half_is_not_a_path(turn):
    from engine.agents.loop.common import TRUNCATED_CALL_NOTE

    raw = json.dumps({"content": WHOLE, "path": "src/prices.py"})
    done = turn(llama(("write_file", raw[:-5])))
    assert done.results == [TRUNCATED_CALL_NOTE] and list(turn.root.iterdir()) == []


def test_two_calls_the_first_whole(turn):
    from engine.agents.loop.common import TRUNCATED_CALL_NOTE

    first = json.dumps({"path": "a.txt", "content": "one\n"})
    second = json.dumps({"path": "prices.py", "content": CUT})[:-2]
    done = turn(llama(("write_file", first), ("write_file", second)),
                call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL))
    assert done.results[0] == TRUNCATED_CALL_NOTE and "first 15 lines are kept" in done.results[1]
    assert turn.text("a.txt") is None and turn.text("prices.py") == WHOLE   # the first: refused with its note, as before


@pytest.mark.parametrize("again", [WHOLE, WHOLE.replace("Prices.", "The prices of the shop.")])
def test_the_whole_file_sent_again_is_written_once(turn, again):
    done = turn(cut("prices.py", CUT), call("write_file", path="prices.py", content=again))
    assert turn.text("prices.py") == again and done.final == "All finished."


def test_the_rest_sent_with_write_file_joins_the_first_part(turn):
    turn(cut("prices.py", CUT), call("write_file", path="prices.py", content=TAIL.lstrip("\n")))
    assert turn.text("prices.py").count("def ") == 3 and turn.text("prices.py").startswith(HEAD)


def test_a_second_cut_adds_to_the_first(turn):
    more = "def rounded(price):\n    return math.floor(price * 100) / 100\n\n\n" + "\n\n".join(
        f"def tax_{n}(price):\n    return price * {n}\n" for n in range(6))
    done = turn(cut("prices.py", CUT), cut("prices.py", more + "\n\ndef last(pri"))
    [(name, text)] = cut_write.pending(done.loop)
    assert name == "prices.py" and text.startswith(HEAD) and "def tax_5" in text and "def last" not in text


def test_a_turn_that_ends_first_says_the_file_is_not_written(turn):
    from engine.agents.loop import coding_close

    done = turn(cut("prices.py", CUT))
    reminded = [m["content"] for m in done.server.requests[-1]["messages"] if "is NOT written: only" in str(m["content"])]
    assert len(reminded) == 1                                            # one more chance, then the answer says it
    assert "prices.py" in done.final and "not written yet" in done.final
    for lines in (coding_close.facts(done.loop, time_over=True), coding_close.facts(done.loop),
                  coding_close.test_facts(done.loop)):                   # the closings by time and by steps
        assert sum("NOT written: prices.py" in line for line in lines) == 1


def test_a_file_changed_in_between_is_not_touched(turn):
    theirs = "print('written by somebody else')\n"

    def rest():
        (turn.root / "prices.py").write_text(theirs, encoding="utf-8")
        return call("edit_file", path="prices.py", old_text=LAST, new_text=LAST + "\n" + TAIL)

    turn(cut("prices.py", CUT), rest)
    assert turn.text("prices.py") == theirs


@pytest.mark.parametrize("path, options", [
    ("../outside.py", {}),                                                # outside the project
    (".git/hooks/prices.py", {}),                                         # a protected path
    ("../outside.py", {"full": True, "computer": False}),                 # ... whatever was approved for the chat
    ("locked.py", {"full": True}),                                        # a file the request said not to change
    ("prices.py", {"auto": ("edit_file",)}),                              # write_file asks: the dialog would not show it
    ("prices.py", {"plan": True}),
])
def test_what_a_write_may_not_do_a_kept_part_may_not_either(turn, monkeypatch, services, path, options):
    from engine.agents.loop.common import TRUNCATED_CALL_NOTE
    from engine.coding.workspace import protected_paths

    real = protected_paths.write_problem
    monkeypatch.setattr(protected_paths, "write_problem", lambda target, context: (
        "protected" if target.name == "locked.py" else real(target, context)))

    if "auto" in options:
        services.permissions.set_policy("write_file", "ask")
    done = turn(cut(path, CUT), **options)
    assert done.results == [TRUNCATED_CALL_NOTE] and cut_write.pending(done.loop) == []


def test_a_cut_edit_is_not_applied(turn):
    from engine.agents.loop.common import TRUNCATED_CALL_NOTE

    (turn.root / "prices.py").write_text(WHOLE, encoding="utf-8")
    raw = json.dumps({"path": "prices.py", "old_text": LAST, "new_text": CUT})[:-2]
    done = turn(call("read_file", path="prices.py"), llama(("edit_file", raw)))
    assert turn.text("prices.py") == WHOLE and done.results[1] == TRUNCATED_CALL_NOTE


def test_a_short_part_is_not_worth_keeping(turn):
    from engine.agents.loop.common import TRUNCATED_CALL_NOTE

    assert turn(cut("prices.py", "import math\n\nX = 1\nY =")).results == [TRUNCATED_CALL_NOTE]


def test_a_rest_that_repeats_the_imports_says_what_it_replaces(turn):
    """It looks like the file written again and stands alone, as today; the functions left behind are named."""
    rest = "\"\"\"Prices.\"\"\"\n\nimport math\n" + TAIL
    done = turn(cut("prices.py", CUT), call("write_file", path="prices.py", content=rest))
    assert turn.text("prices.py").count("def ") == 1
    assert "which also defined: net, gross" in " ".join(done.results)


def test_a_whole_call_before_a_cut_one_the_backend_dropped_keeps_its_own_note():
    whole = {"id": "one", "name": "read_file", "arguments": {"path": "a.py"}}
    collected = cut_write.Collector()
    collected.feed({"message": {"tool_call_delta": [
        {"index": 0, "name": "read_file", "arguments": '{"path": "a.py"}'},
        {"index": 1, "name": "write_file", "arguments": '{"path": "b.py", "content": "import os\\n'}]}})
    answered = SimpleNamespace(content="", tool_calls=[whole], cut_notes={})
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(cut_write, "_keep", lambda *_args: "kept")
        patch.setattr("engine.agents.loop.dialect_hooks.inbound", lambda *_args: None)
        cut_write.resolve(SimpleNamespace(), answered, {"done_reason": "length", "eval_count": 9}, collected, {})
    assert [call["name"] for call in answered.tool_calls] == ["read_file", "write_file"]
    assert list(answered.cut_notes.values()) == ["kept"] and "one" not in answered.cut_notes
