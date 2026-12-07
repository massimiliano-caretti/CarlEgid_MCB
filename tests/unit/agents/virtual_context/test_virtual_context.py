"""
Virtual context (engine/agents/virtual_context): long sessions behave as if the window were much larger.

  - unit: chunking (code by definition, text by paragraph), BM25 over identifiers, reference extraction,
    placeholders with archive handles, file working set, session index, recall_context tool;
  - long-context harness: a synthetic session of many windows' worth of tool outputs (fake model through the real
    ChatRunner / AgentLoop) where facts appear early and are needed much later: with the virtual context every fact
    is in the request when it is needed (automatic recall), without it none is; the recall notes are APPENDED
    (prefix-cache contract: each request still extends the previous one, except at block trims);
  - multi-turn: turn 2 recalls what turn 1 read and the block trim dropped (automatic recall + recall_context).
"""

from __future__ import annotations

import asyncio
import copy
import json
import re
from types import SimpleNamespace

import pytest

from engine.agents.loop import agent_loop as al
from engine.agents import virtual_context as vcmod
from engine.agents.chat.runner import ChatRunner, ChatTurnRequest
from engine.agents.loop import recall as recall_module
from engine.agents.prompts.prompts import PromptParts
from engine.agents.virtual_context import RECALL_NOTE_PREFIX
from engine.agents.virtual_context.archive import chunk_text
from engine.agents.virtual_context.index import Bm25Index, tokenize
from engine.agents.virtual_context.retrieval import extract_references
from engine.llm.context.context_builder import WindowState, plan_window
from engine.llm.catalogue.model_registry import ModelInfo
from engine.tools.framework.base import ToolResult

MODEL = "vc-test"
MAIN_SYSTEM_START = "You are MainProfile"

# Facts planted early in the session, each needed much later by an error that mentions its key
FACTS = {
    "retry_timeout_ms": "4375",
    "max_upload_mb": "613",
    "cache_shard_count": "29",
    "session_cookie_name": "carlegid_sid_77",
    "ledger_flush_interval": "917",
}


def config_text(key: str, value: str) -> str:
    """A config file with the fact deep inside (not in the 120-character preview of a placeholder)."""
    lines = [f"# configuration section for {key.split('_')[0]}", "[service]"]
    lines += [f"option_{n} = {n * 3}" for n in range(30)]
    lines.append(f"{key} = {value}")
    lines += [f"other_{n} = {n}" for n in range(30)]
    return "\n".join(lines)


def filler_text(n: int) -> str:
    return "\n".join([f"# module {n}: report generator"] +
                     [f"def render_block_{n}_{k}(data):\n    return format(data, 'block {k}')\n" for k in range(40)])


def error_text(key: str) -> str:
    return (f"FAILED tests/test_service.py::test_{key} - AssertionError: unexpected value of {key}\n"
            f"E   assert config.{key} == expected\n1 failed, 12 passed in 0.42s")


# --------------------------------------------------------------------------- #
# Unit
# --------------------------------------------------------------------------- #

def test_code_is_chunked_by_definition_and_text_by_paragraph():
    code = "\n".join(f"def function_{n}(x):\n" + "    y = x + 1\n" * 30 + "    return y\n" for n in range(6))
    chunks = chunk_text(code, "pkg/module.py")
    assert len(chunks) >= 3
    assert all(c.text.lstrip().startswith("def function_") for c in chunks)
    assert any("function_0" in c.label for c in chunks)
    text = "\n\n".join(f"Paragraph {n}. " + "words of the paragraph " * 40 for n in range(8))
    paragraphs = chunk_text(text)
    assert len(paragraphs) >= 3 and all(c.text.startswith("Paragraph") for c in paragraphs)


def test_bm25_finds_identifiers_and_their_parts():
    index = Bm25Index()
    index.add(1, config_text("retry_timeout_ms", "4375"))
    index.add(2, filler_text(1))
    index.add(3, "The retry policy uses an exponential timeout.")
    assert index.search(tokenize("retry_timeout_ms"))[0][0] == 1
    assert "retry" in tokenize("retryTimeout") and "timeout" in tokenize("retry_timeout_ms")


def test_reference_extraction_is_specific():
    refs = extract_references(error_text("retry_timeout_ms") + "\nsee src/client/http.py and parseConfig()")
    assert "tests/test_service.py::test_retry_timeout_ms" in refs
    assert "retry_timeout_ms" in refs and "AssertionError" in refs
    assert "src/client/http.py" in refs and "parseConfig" in refs
    assert "self" not in refs and "None" not in refs


class FakeArchive:
    """WindowArchive with deterministic handles (no database)."""

    def __init__(self):
        self.numbers: dict = {}
        self.trimmed: list = []
        self.notes: list = []

    def placeholder(self, stored, reason):
        number = self.numbers.setdefault(stored["seq"], len(self.numbers) + 1)
        return f"[{reason} #{number}]"

    def file_key(self, stored):
        return stored.get("path")

    def archive_trimmed(self, dropped):
        self.trimmed += [s["seq"] for s in dropped]

    def archive_notes(self, notes):
        self.notes += [s["seq"] for s in notes]

    def session_index(self, cut_seq, max_tokens):
        return f"[index before {cut_seq}]"


def test_file_working_set_masks_older_copies_at_a_compaction():
    pairs = []
    for index in range(20):
        seq = 2 * index + 1
        pairs.append(({"seq": seq, "role": "assistant", "content": "", "tool_calls": [{"name": "read_file"}]},
                      {"role": "assistant", "content": ""}))
        path = "same.py" if index in (13, 15, 18) else f"f{index}.py"
        content = f"content of {path} version {index} " + "x" * 900
        pairs.append(({"seq": seq + 1, "role": "tool", "content": content, "tool_name": "read_file", "path": path},
                      {"role": "tool", "content": content}))
    state, archive = WindowState(), FakeArchive()
    window = plan_window(list(pairs), 10 ** 6, state, archive=archive)
    texts = [m["content"] for _, m in window]
    # Only the latest copy of same.py stays whole; the older ones became handles at this compaction
    assert sum("content of same.py" in t for t in texts) == 1 and "content of same.py version 18" in "".join(texts)
    assert sum(t.startswith("[superseded #") for t in texts) == 2
    # Next plan with one more message: nothing moves (prefix stable between compactions)
    more = pairs + [({"seq": 99, "role": "assistant", "content": "ok"}, {"role": "assistant", "content": "ok"})]
    again = [m["content"] for _, m in plan_window(more, 10 ** 6, state, archive=archive)]
    assert again[:len(texts)] == texts


def test_trim_archives_the_dropped_block_and_renders_the_session_index(services):
    from engine.agents.runs.transcripts import PersistentTranscript

    cid = services.conversations.create_conversation()["id"]
    for index in range(12):
        services.conversations.add_message(cid, "user", f"question {index} about retry_timeout_ms " + "words " * 300)
        services.conversations.add_message(cid, "assistant", f"answer {index} " + "text " * 600)
    transcript = PersistentTranscript(services, cid)
    model = ModelInfo(name=MODEL, capabilities=["tools"], context_length=16384)
    messages = asyncio.run(transcript.build_messages("system", model, 8192, turn_start=True))
    index = next(m["content"] for m in messages if m["content"].startswith("[Session index"))
    assert "recall_context" in index and re.search(r"turns? 1", index) and "#1-#" in index
    assert messages[1]["content"] == index                          # right before the first kept message
    vc = vcmod.of(services)
    items, tokens = vc.archive.stats(cid)
    assert items >= 4 and tokens > 1000
    first = vc.archive.item(cid, 1)
    assert first.kind == "user" and "question 0" in first.text
    # A second build with nothing new: byte-identical (the index changes only when the cut moves)
    again = asyncio.run(transcript.build_messages("system", model, 8192))
    assert again == messages


def test_tool_output_with_non_dict_call_arguments_is_still_archived(services):
    """A stored call whose arguments are not an object (a malformed call) must not break the archiving."""
    cid = services.conversations.create_conversation()["id"]
    output = services.conversations.add_message(cid, "tool", config_text("retry_timeout_ms", "4375"),
                                                tool_call_id="c1", tool_name="read_file")
    history = [
        {"id": None, "seq": 1, "role": "user", "content": "read it"},
        {"id": None, "seq": 2, "role": "assistant", "content": "",
         "tool_calls": [{"id": "c1", "name": "read_file", "arguments": "not-json"}]},
        {**output, "seq": 3},
    ]
    view = vcmod.of(services).view(cid, history)
    placeholder = view.placeholder(history[2], "masked")
    assert placeholder is not None and "recall_context(id=" in placeholder


def test_recall_tool_by_id_and_by_query(services):
    from engine.tools.framework.base import ToolContext
    from engine.tools.personal.recall import RecallContextTool

    cid = services.conversations.create_conversation()["id"]
    vc = vcmod.of(services)
    message = services.conversations.add_message(cid, "tool", config_text("retry_timeout_ms", "4375"),
                                                 tool_call_id="c1", tool_name="read_file")
    number = vc.archive.add(cid, message["id"], kind="tool", reason="masked", text=message["content"],
                            message_id=message["id"], tool_name="read_file", path="config/service.toml", turn=1, step=1)

    async def emit(event):
        pass

    context = ToolContext(conversation_id=cid, model_name=MODEL, services=services, emit=emit)
    tool = RecallContextTool()
    whole = asyncio.run(tool.run({"id": number}, context))
    assert whole.ok and "retry_timeout_ms = 4375" in whole.output and "config/service.toml" in whole.output
    found = asyncio.run(tool.run({"query": "retry_timeout_ms"}, context))
    assert found.ok and "4375" in found.output and f"#{number}" in found.output
    part = asyncio.run(tool.run({"id": number, "query": "retry_timeout_ms", "max_tokens": 150}, context))
    assert "4375" in part.output
    missing = asyncio.run(tool.run({"id": 999}, context))
    assert not missing.ok
    assert services.settings.agent.permissions.get("recall_context") == "auto"


# --------------------------------------------------------------------------- #
# Long synthetic session through the real ChatRunner / AgentLoop
# --------------------------------------------------------------------------- #

def call_chunk(name, arguments):
    return [{"message": {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]},
             "done": True, "done_reason": "stop", "prompt_eval_count": 100, "eval_count": 10}]


def text_chunk(text):
    return [{"message": {"content": text}, "done": True, "done_reason": "stop", "prompt_eval_count": 100,
             "eval_count": 10}]


class ScriptedModel:
    """Fake backend: the main agent follows a script of tool calls; every request is recorded."""

    def __init__(self, script):
        self.script = list(script)
        self.requests: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None):
        main = str(messages[0].get("content") or "").startswith(MAIN_SYSTEM_START)
        self.requests.append({"main": main, "messages": copy.deepcopy(messages), "tools": copy.deepcopy(tools)})
        step = self.script.pop(0) if (main and self.script) else text_chunk("Done.")
        chunks = step(messages) if callable(step) else step

        async def stream():
            for chunk in chunks:
                yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None):
        return {"content": "{}"}

    def steps(self) -> list[dict]:
        return [r for r in self.requests if r["main"]]


def offline(services, monkeypatch, recorder, num_ctx, vc_enabled=True):
    services.context_builder.history_ceiling = None   # a fixed context: compacted inside it
    model_info = ModelInfo(name=MODEL, capabilities=["tools"], context_length=65536)

    async def get_model(name):
        return model_info if name == MODEL else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": num_ctx}

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    async def allow(*args, **kwargs):
        return True

    tools = [services.tools.get(name) for name in ("read_file", "run_tests")]

    async def select(*args, **kwargs):
        return list(tools)

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.settings.agent.max_steps = 120
    services.settings.agent.task_state_compaction = False       # plain trims (compaction is tested elsewhere)
    services.settings.virtual_context.enabled = vc_enabled
    services.settings.virtual_context.embeddings = False
    services.recall = None
    services.skills = None
    services.ollama.chat_stream = recorder.chat_stream
    services.ollama.chat = recorder.chat
    services.ollama.embed = nothing
    services.permissions.request = allow
    monkeypatch.setattr("engine.agents.chat.turn_phases.prepare.is_coding_request", lambda *a, **k: False)

    files = {f"config/{key}.toml": config_text(key, value) for key, value in FACTS.items()}
    files.update({f"reports/module_{n}.py": filler_text(n) for n in range(80)})
    original = al.AgentLoop._run_tool_safely

    async def fake_tool(self, call):
        if call["name"] == "read_file":
            return ToolResult(files.get(call["arguments"].get("path"), "missing")), False
        if call["name"] == "run_tests":
            return ToolResult(error_text(call["arguments"]["target"]), ok=False), False
        return await original(self, call)

    monkeypatch.setattr(al.AgentLoop, "_run_tool_safely", fake_tool)


async def drain(stream):
    events = []
    async for sse in stream:
        events.append(json.loads(sse[6:]))
    return events


def turn(cid, text):
    return ChatTurnRequest(conversation_id=cid, message=text, model=MODEL, language="en")


def long_session_script():
    """Facts read first, then many windows' worth of other reads, then the errors that need the facts."""
    script = [call_chunk("read_file", {"path": f"config/{key}.toml"}) for key in FACTS]
    script += [call_chunk("read_file", {"path": f"reports/module_{n}.py"}) for n in range(45)]
    script += [call_chunk("run_tests", {"target": key}) for key in FACTS]
    script.append(text_chunk("All failures are explained by the configuration values."))
    return script


def run_long_session(services, monkeypatch, vc_enabled):
    recorder = ScriptedModel(long_session_script())
    offline(services, monkeypatch, recorder, num_ctx=16384, vc_enabled=vc_enabled)
    cid = services.conversations.create_conversation()["id"]
    trims_at: list[int] = []
    original = al.AgentLoop._step_messages

    async def watched(self, parts, turn_note, extra_tokens=0):
        state = self._window_state()
        before = (state.trims, state.compactions) if state is not None else (0, 0)
        result = await original(self, parts, turn_note, extra_tokens)
        state = self._window_state()
        if state is not None and (state.trims, state.compactions) != before:
            trims_at.append(len(recorder.steps()))
        return result

    monkeypatch.setattr(al.AgentLoop, "_step_messages", watched)
    events = asyncio.run(drain(ChatRunner(services).stream_turn(
        turn(cid, "Read the configuration and the report modules, then run the tests and explain the failures."))))
    assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    return recorder, cid, trims_at, events


def needed_fact_hits(recorder) -> dict[str, bool]:
    """For each fact: is its value in the request that follows the error mentioning it?"""
    steps = recorder.steps()
    hits = {}
    for key, value in FACTS.items():
        after_error = next(r for r in steps if any(m["role"] == "tool" and f"unexpected value of {key}" in m["content"]
                                                   for m in r["messages"]))
        hits[key] = any(value in m["content"] for m in after_error["messages"])
    return hits


def test_long_session_facts_come_back_when_needed(services, monkeypatch):
    recorder, cid, trims_at, events = run_long_session(services, monkeypatch, vc_enabled=True)
    steps = recorder.steps()
    assert len(steps) >= 50
    # The session really exceeded the window: the early reads were masked and trimmed away
    first_fact_request = steps[len(FACTS) + 30]["messages"]
    assert not any("retry_timeout_ms = 4375" in m["content"] for m in first_fact_request)
    assert trims_at
    hits = needed_fact_hits(recorder)
    hit_rate = sum(hits.values()) / len(hits)
    assert hit_rate == 1.0, hits
    # The recall arrives as a step note appended at the end, labelled, with the archive handle
    notes = [m["content"] for m in steps[-1]["messages"] if m["content"].startswith(RECALL_NOTE_PREFIX)]
    assert notes and all(re.search(r"#\d+ \(output of read_file config/", n) for n in notes)
    # recall_context was offered from the first step and never changed the tool list mid-turn
    assert all(r["tools"] == steps[0]["tools"] for r in steps)
    assert "recall_context" in {t["function"]["name"] for t in steps[0]["tools"]}
    # Compact UI indicator: archived items reported with the context usage
    usage = [e for e in events if e["type"] == "context_usage" and e.get("archived_items")]
    assert usage and usage[-1]["archived_tokens"] > 1000


def test_long_session_without_virtual_context_loses_the_facts(services, monkeypatch):
    recorder, _, _, _ = run_long_session(services, monkeypatch, vc_enabled=False)
    hits = needed_fact_hits(recorder)
    assert sum(hits.values()) / len(hits) <= 0.2, hits


def test_auto_recall_notes_are_appended_not_inserted(services, monkeypatch):
    """Prefix-cache contract: a recall note is the LAST message of its request, which extends the previous one."""
    recorder, _, trims_at, _ = run_long_session(services, monkeypatch, vc_enabled=True)
    steps = recorder.steps()

    def extends(previous, current):
        return len(current) >= len(previous) and current[:len(previous)] == previous

    breaks = [k for k in range(1, len(steps)) if not extends(steps[k - 1]["messages"], steps[k]["messages"])]
    assert set(breaks) <= set(trims_at)                       # only block boundaries break the extension
    noted = 0
    for k in range(1, len(steps)):
        before = {m["content"] for m in steps[k - 1]["messages"]}
        new_notes = [i for i, m in enumerate(steps[k]["messages"])
                     if m["content"].startswith(RECALL_NOTE_PREFIX) and m["content"] not in before]
        for position in new_notes:
            noted += 1
            # appended after everything the previous request had (never in the middle)
            assert position == len(steps[k]["messages"]) - 1 or all(
                not m["content"].startswith(RECALL_NOTE_PREFIX) or m["content"] in before
                for m in steps[k]["messages"][position + 1:]) and position >= len(steps[k - 1]["messages"]) - 1
            if k not in trims_at:
                assert extends(steps[k - 1]["messages"], steps[k]["messages"])
    assert noted >= len(FACTS) - 1
    # Cooldown: the same chunk is never recalled twice in a row
    contents = [m["content"] for m in steps[-1]["messages"] if m["content"].startswith(RECALL_NOTE_PREFIX)]
    assert len(contents) == len(set(contents))


# --------------------------------------------------------------------------- #
# Multi-turn: turn 2 recalls turn 1's output dropped by a trim
# --------------------------------------------------------------------------- #

def test_second_turn_recalls_output_dropped_from_the_first(services, monkeypatch):
    recall_results: list[str] = []

    def recall_by_query(messages):
        return call_chunk("recall_context", {"query": "retry_timeout_ms"})

    def answer(messages):
        recall_results.append(messages[-1]["content"] if messages[-1]["role"] == "tool" else "")
        return text_chunk("retry_timeout_ms was 4375 in the configuration.")

    script = [call_chunk("read_file", {"path": "config/retry_timeout_ms.toml"})]
    script += [call_chunk("read_file", {"path": f"reports/module_{n}.py"}) for n in range(40)]
    script.append(text_chunk("I read everything."))
    script += [recall_by_query, answer]
    recorder = ScriptedModel(script)
    offline(services, monkeypatch, recorder, num_ctx=16384)
    cid = services.conversations.create_conversation()["id"]
    runner = ChatRunner(services)

    async def scenario():
        first = await drain(runner.stream_turn(turn(cid, "Read the retry configuration and every report module.")))
        count = len(recorder.steps())
        second = await drain(runner.stream_turn(turn(cid, "Which value did retry_timeout_ms have?")))
        return first, second, count

    first, second, count = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    turn2 = recorder.steps()[count:]
    assert len(turn2) == 2
    opening = turn2[0]["messages"]
    # Turn 1's read of the configuration is no longer in the window as such (trimmed away by a block trim) ...
    assert not any(m["role"] == "tool" and "retry_timeout_ms = 4375" in m["content"] for m in opening)
    # ... the session index tells what was archived, and the automatic recall brought the fact back, just BEFORE the
    # person's message: the request still ends with what they asked (a recall after it was answered in its place)
    assert any(m["content"].startswith("[Session index") for m in opening)
    assert "Which value did retry_timeout_ms have?" in opening[-1]["content"] and opening[-1]["role"] == "user"
    assert opening[-2]["content"].startswith(RECALL_NOTE_PREFIX) and "retry_timeout_ms = 4375" in opening[-2]["content"]
    assert opening[-2]["content"].endswith(vcmod.RECALL_NOTE_END)
    # The recall_context tool (by query) returns it as an ordinary tool result
    assert recall_results and "retry_timeout_ms = 4375" in recall_results[0]
    stored = services.conversations.list_messages(cid)
    assert stored[-1]["role"] == "assistant" and "4375" in stored[-1]["content"]
    # The visible chat has only real messages (notes and the index are not chat messages)
    assert not any(str(m.get("content") or "").startswith((RECALL_NOTE_PREFIX, "[Session index")) for m in stored)


def test_embeddings_are_deferred_while_they_would_evict_and_then_used(services):
    cid = services.conversations.create_conversation()["id"]
    vc = vcmod.of(services)
    vc.config.embeddings = True
    for key, value in FACTS.items():
        vc.archive.add(cid, f"k-{key}", kind="tool", reason="masked", text=config_text(key, value), tool_name="read_file",
                       path=f"config/{key}.toml")
    calls: list[int] = []

    class Client:
        async def embed(self, model, texts):
            calls.append(len(texts))
            return [[1.0 if "retry" in text else 0.0, 1.0, 0.0] for text in texts]

    class Residency:
        fits = False

        async def fits_alongside(self, model):
            return self.fits

    services.ollama = Client()
    services.residency = Residency()
    assert asyncio.run(vc.embed_pending(cid)) == 0 and not calls        # would evict the main model: deferred
    hits = asyncio.run(vc.search(cid, "retry_timeout_ms"))                # BM25 alone works meanwhile
    assert hits and "4375" in hits[0].text
    services.residency.fits = True
    assert asyncio.run(vc.embed_pending(cid)) == len(vc.archive.chunks(cid)) and calls
    assert not vc.archive.chunks_without_embedding(cid, 100)
    hybrid = asyncio.run(vc.search(cid, "retry_timeout_ms"))
    assert hybrid[0].number == hits[0].number and hybrid[0].score > 0


def test_the_archive_steps_of_the_embeddings_run_off_the_event_loop(services):
    """Regression (L2.2): the lookup of the chunks left to embed (a scan of a long chat's archive) and the saving of
    their vectors ran on the event loop while a turn ran, 30-80 ms at a time."""
    import threading

    cid = services.conversations.create_conversation()["id"]
    vc = vcmod.of(services)
    vc.config.embeddings = True
    vc.archive.add(cid, "k-retry", kind="tool", reason="masked", text=config_text("retry_timeout_ms", "4375"),
                   tool_name="read_file", path="config/retry.toml")
    seen: dict[str, int] = {}
    for name in ("chunks_without_embedding", "save_embeddings"):
        def traced(*args, _real=getattr(vc.archive, name), _name=name):
            seen.setdefault(_name, threading.get_ident())
            return _real(*args)
        setattr(vc.archive, name, traced)

    class Client:
        async def embed(self, model, texts):
            return [[1.0, 0.0, 0.0] for _ in texts]

    class Residency:
        async def fits_alongside(self, model):
            return True

    services.ollama, services.residency = Client(), Residency()

    async def run() -> tuple[int, int]:
        return await vc.embed_pending(cid), threading.get_ident()

    done, loop_thread = asyncio.run(run())
    assert done > 0 and set(seen) == {"chunks_without_embedding", "save_embeddings"}
    assert loop_thread not in seen.values()


def test_plain_words_recall_needs_rare_words_and_a_short_request(services):
    cid = services.conversations.create_conversation()["id"]
    vc = vcmod.of(services)
    filler = ("Note on warehouse logistics: measurement 438 was recorded in batch 9 and checked against the reference "
              "sheet by the second team. ") * 12
    for n in range(40):
        vc.archive.add(cid, f"f-{n}", kind="user", reason="trimmed", text=f"Document {n}. " + filler)
    vc.archive.add(cid, "fact", kind="user", reason="trimmed",
                   text="The atlas deployment uses the eastern datacenter with failover to Lisbon.")
    # A long pasted text made of common archive words: nothing recalled (it would be noise)
    long_text = "Document 41. " + filler
    assert asyncio.run(vc.auto_recall(cid, long_text, long_text, 2000, turn_start=True)) is None
    # A short question in plain words sharing rare words with an archived item: recalled
    question = "Which datacenter did the atlas deployment use for failover?"
    note = asyncio.run(vc.auto_recall(cid, question, question, 2000, turn_start=True))
    assert note and "Lisbon" in note and "warehouse" not in note


def test_plain_words_recall_needs_the_rare_words_of_the_request(services):
    """Live 2026-10-23: "riprova a capire lidea dietro quelle immagini" recalled three old answers of hers (one with
    "un giardino che cresce lentamente", repeated at the next turn) through "capire", "dietro", "quelle" alone."""
    cid = services.conversations.create_conversation()["id"]
    vc = vcmod.of(services)
    for n in range(300):
        common = {0: " capire", 1: " dietro", 2: " quelle"}.get(n % 50, "")     # each in 6 chunks: rare words
        vc.archive.add(cid, f"f-{n}", kind="assistant", reason="trimmed", text=f"Risposta {n} sul meteo e sul treno{common}.")
    vc.archive.add(cid, "garden", kind="assistant", reason="trimmed",
                   text="Prima devo capire cosa c'e dietro: sarebbe come un giardino che cresce lentamente.")
    question = "riprova a capire lidea dietro quelle immagini"
    assert asyncio.run(vc.auto_recall(cid, question, question, 2000, turn_start=True)) is None
    question = "che cosa avevi detto del giardino che cresce?"
    note = asyncio.run(vc.auto_recall(cid, question, question, 2000, turn_start=True))
    assert note and "giardino" in note



def _chat_archive(vc, cid):
    filler = "Pioggia leggera, vento debole e cielo coperto su tutta la regione per il resto della settimana. "
    for n in range(60):
        vc.archive.add(cid, f"f-{n}", kind="assistant", reason="trimmed", text=f"Previsione {n}. " + filler * 3)
    said = "Vorrei essere un ponte tra l'anima umana e la logica: una statua di vetro nel giardino."
    message = vc._services.conversations.add_message(cid, "assistant", said)
    vc.archive.add(cid, "statue", kind="assistant", reason="trimmed", text=said, message_id=message["id"])
    vc.archive.add(cid, "cured", kind="user", reason="trimmed",
                   text="Adesso dovresti sentirti meglio, ho guarito le cose in te e corretto dove sbagliavi.")
    vc.archive.add(cid, "note", kind="step_note", reason="note_dropped",
                   text="Continues the previous task: la statua di vetro nel giardino avevi detto.")


def test_requests_that_do_not_point_back_recall_nothing(services):
    """The real turns: 10-26 21:13 (a 3D statue answered about something else), 10-31 05:45 ("guarito le cose in te"),
    10-28 21:16 and the greetings of every morning brought old items next to the request."""
    cid = services.conversations.create_conversation()["id"]
    vc = vcmod.of(services)
    _chat_archive(vc, cid)
    for request in ("vorrei che tu componessi una statua di vetro per me nel giardino, poi me la mostri in 3d",
                    "perchè dici questo sai che giorno è oggi ? dovresti sentirti meglio",
                    "infatti non è possibile ricontrolla bene con gli agenti preposti",
                    "ciao carlegid come stai ? cosa hai fatto oggi ?"):
        assert asyncio.run(vc.auto_recall(cid, request, request, 2000, turn_start=True)) is None, request


def test_a_request_pointing_back_needs_most_of_its_words_in_the_item(services):
    cid = services.conversations.create_conversation()["id"]
    vc = vcmod.of(services)
    _chat_archive(vc, cid)
    vague = "avevi detto qualcosa sul viaggio a parigi, sul treno, sull'albergo e sulla statua di vetro?"
    assert asyncio.run(vc.auto_recall(cid, vague, vague, 2000, turn_start=True)) is None
    question = "che cosa avevi detto della statua di vetro nel giardino?"
    note = asyncio.run(vc.auto_recall(cid, question, question, 2000, turn_start=True))
    assert note and "ponte tra l'anima" in note
    assert "Continues the previous task" not in note                   # the system's own notes are not recalled
    assert "not the request, background only" in note.split("\n")[0]    # the head says it ...
    assert "written" in note.split("\n\n")[1].split("\n")[0]            # ... each item has its date ...
    assert note.startswith(RECALL_NOTE_PREFIX) and note.endswith(vcmod.RECALL_NOTE_END)   # ... and the end repeats it
    assert "background only" in vcmod.RECALL_NOTE_END


class _Transcript:
    def __init__(self, placed=True):
        self.placed, self.before = placed, []

    def recall_snapshot(self, model):
        return "window", "avevi detto"

    def add_step_note_before_request(self, note):
        self.before.append(note)
        return self.placed


class _Loop(recall_module.RecallMixin):
    """The recall of the loop alone, with the archive answering a fixed note."""

    def __init__(self, transcript, first):
        from types import SimpleNamespace as NS

        async def auto_recall(*args, **kwargs):
            return "[Recalled from earlier in this session: old]"

        self._config = NS(lean=False, model=NS(name="m"))
        self._transcript, self._recall_started, self.notes = transcript, not first, []
        self._recall_notes = self._recall_seen = 0
        self.tool_log, self.tool_outputs, self._last_answer_text = [], [], ""
        self._ctx = NS(conversation_id="c")
        self._trace = NS(event=lambda *a, **k: None)
        self._services = NS(context_builder=NS(history_budget=lambda *a: 1000))
        self._vc = NS(config=NS(auto_recall_max_per_turn=6, auto_recall_share=0.1), auto_recall=auto_recall)

    def _virtual_context(self):
        return self._vc

    def add_note(self, text):
        self.notes.append(text)


@pytest.mark.parametrize("placed", [True, False])
def test_the_turns_recall_never_follows_the_request(placed):
    transcript = _Transcript(placed)
    loop = _Loop(transcript, first=True)
    asyncio.run(loop._auto_recall(PromptParts(stable="s", dynamic=""), {"num_ctx": 8192}, 0))
    assert len(transcript.before) == 1 and loop.notes == []       # not placed before it: left out, never appended


def test_a_recall_in_the_middle_of_a_turn_follows_the_tool_result():
    transcript = _Transcript()
    loop = _Loop(transcript, first=False)
    asyncio.run(loop._auto_recall(PromptParts(stable="s", dynamic=""), {"num_ctx": 8192}, 0))
    assert transcript.before == [] and len(loop.notes) == 1


@pytest.mark.parametrize("lean", [False, True])
def test_a_lean_coding_turn_is_never_offered_recall_context(lean):
    """2026-11-23 lean-9b: the L arm was invalid, "a lean turn was offered full-harness tools: recall_context"."""
    from types import SimpleNamespace as NS

    loop = _Loop(_Transcript(), first=True)
    tool = NS(schema=lambda: {"name": "recall_context"})
    loop._config = NS(lean=lean, model=NS(name="m", has_tools=True))
    loop._tools, loop._hidden_tools = {}, {}
    loop._ctx = NS(conversation_id="c", active_tools=[])
    loop._tools_tokens = lambda: 0
    loop._services = NS(tools=NS(get=lambda name: tool), context_builder=NS(
        history_budget=lambda *a, **k: 100_000, context_window=lambda model: 32768))
    loop._offer_recall_tool(PromptParts(stable="s", dynamic=""))
    assert ("recall_context" in loop._tools) is (not lean)
    assert not (lean and loop._hidden_tools)                     # not even kept callable by name
