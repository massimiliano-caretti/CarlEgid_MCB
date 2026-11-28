"""
Per-model-family profiles (engine/llm/catalogue/model_families.py): detection from /api/show (name, template, architecture),
the generic profile = today's behaviour exactly, family tool-call text formats (engine/agents/loop/tool_call_repair.py),
few-shot rules, stops, thinking, the turn-note hint, and a MULTI-TURN chat through the chat runner with a
Llama-family model (hint in the turn note only, prefix contract kept, a <|python_tag|> call recovered).
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import SimpleNamespace

import pytest

from engine.agents.tool_choice.few_shot import FEW_SHOT_SECTION, few_shot_section
from engine.agents.loop.tool_call_repair import FAMILY_FORMATS, parse_text_tool_calls
from engine.llm.catalogue import model_families as F
from engine.llm.catalogue.model_registry import ModelInfo, ModelRegistry
from engine.storage.temporary_chat import chat_folder

QWEN_TEMPLATE = "{{- if .Messages }}<|im_start|>system\n{{ .System }}<|im_end|>\n<tool_call>"
LLAMA_TEMPLATE = "<|start_header_id|>system<|end_header_id|>\n<|python_tag|>"
GEMMA_TEMPLATE = "<start_of_turn>user\n{{ .Prompt }}<end_of_turn>"
HARMONY_TEMPLATE = "<|start|>assistant<|channel|>final<|message|>"
KNOWN = {"read_file", "search_code"}


@pytest.mark.parametrize("name,family,architecture,template,expected", [
    ("qwen3-coder:30b", "qwen3moe", "qwen3moe", QWEN_TEMPLATE, "qwen"),
    ("local-coder:fast", "qwen2", "qwen2", QWEN_TEMPLATE, "qwen"),                 # custom name: the template says it
    ("llama3.1:8b", "llama", "llama", LLAMA_TEMPLATE, "llama"),
    ("deepseek-r1:8b", "qwen3", "qwen3", QWEN_TEMPLATE, "deepseek"),               # the name wins over the base
    ("gemma3:12b", "gemma3", "gemma3", GEMMA_TEMPLATE, "gemma"),
    ("mistral-small3.2:24b", "mistral3", "mistral3", "[SYSTEM_PROMPT][AVAILABLE_TOOLS]", "mistral"),
    ("phi4-mini:3.8b", "phi3", "phi3", "<|system|>x<|end|><|assistant|>", "phi"),
    ("gpt-oss:20b", "gptoss", "gptoss", HARMONY_TEMPLATE, "gpt-oss"),
    ("my-model:latest", "", "gemma2", "", "gemma"),                                # architecture only
    ("my-model:latest", None, None, None, F.GENERIC),
    ("dolphin-llama3:8b", "llama", "llama", LLAMA_TEMPLATE, "llama"),             # 'phi' inside a word is not Phi
])
def test_detect_family(name, family, architecture, template, expected):
    assert F.detect_family(name, family, architecture, template) == expected


def test_registry_records_family_architecture_and_stops(tmp_path):
    class Client:
        async def show_model(self, name):
            return {"capabilities": ["completion", "tools"], "template": LLAMA_TEMPLATE,
                    "parameters": 'num_ctx 8192\nstop "<|eot_id|>"\nstop "<|eom_id|>"',
                    "model_info": {"general.architecture": "llama", "llama.context_length": 131072}}

    registry = ModelRegistry(Client(), tmp_path / "none")
    info = asyncio.run(registry._describe_ollama_model({"name": "custom:1", "details": {"family": "llama"}}))
    assert (info.architecture, info.prompt_family, info.context_length) == ("llama", "llama", 131072)
    assert info.stop_sequences == ["<|eot_id|>", "<|eom_id|>"]
    assert F.family_of(info) == "llama" and "prompt_family" in info.to_dict()


def test_generic_profile_is_todays_behaviour():
    generic = F.PROFILES[F.GENERIC]
    assert generic == F.FamilyProfile() and F.PROFILES["qwen"] == F.FamilyProfile("qwen")
    unknown = ModelInfo(name="mystery:7b", capabilities=["tools", "thinking"])
    assert F.profile_for(unknown) is generic
    assert F.thinking_supported(unknown) is True and F.turn_hint(unknown) == "" and F.stop_sequences(unknown) is None
    assert F.apply_stops({"temperature": 0.5}, unknown) == {"temperature": 0.5}
    model = ModelInfo(name="llama3.1:8b", capabilities=["tools"], parameter_size="8B")
    assert few_shot_section(model, True, 10, F.profile_for(F.PROFILES and ModelInfo(name="qwen3:4b")).few_shot_rules) \
        == FEW_SHOT_SECTION
    # agent.model_profiles: off -> generic for every model
    off = SimpleNamespace(agent=SimpleNamespace(model_profiles="off"))
    assert F.profile_for(model, off) is generic and F.turn_hint(model, off) == ""
    assert F.profile_for(model, SimpleNamespace(agent=SimpleNamespace(model_profiles="auto"))).family == "llama"


def test_family_adjustments(monkeypatch):
    llama = ModelInfo(name="llama3.1:8b", capabilities=["tools"], parameter_size="8B", stop_sequences=["<|eot_id|>"])
    assert F.turn_hint(llama).startswith("[Model notes] Tool calls:")
    assert F.turn_hint(replace(llama, capabilities=[])) == ""                    # no tools: no hint
    section = few_shot_section(llama, True, 10, F.profile_for(llama).few_shot_rules)
    assert section.startswith(FEW_SHOT_SECTION) and section.endswith("use the tool-call format.")
    custom = F.FamilyProfile("llama", stop=("<|eom_id|>",), thinking=False)
    monkeypatch.setitem(F.PROFILES, "llama", custom)
    assert F.stop_sequences(llama) == ["<|eot_id|>", "<|eom_id|>"]              # merged with the model's own
    assert F.apply_stops({"stop": ["X"]}, llama)["stop"] == ["X", "<|eot_id|>", "<|eom_id|>"]
    assert F.thinking_supported(replace(llama, capabilities=["tools", "thinking"])) is False


# --------------------------------------------------------------------------- #
# Tool-call text formats
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("fmt,text,expected_rest", [
    ("python_tag", '<|python_tag|>{"name": "read_file", "parameters": {"path": "a.py"}}<|eom_id|>', ""),
    ("json_parameters", '{"name": "read_file", "parameters": {"path": "a.py"}}', ""),
    ("json_parameters", '```json\n[{"name": "read_file", "parameters": {"path": "a.py"}}]\n```', ""),
    ("tool_code", 'Let me look.\n```tool_code\nread_file(path="a.py")\n```', "Let me look."),
    ("deepseek_tags", '<｜tool▁calls▁begin｜><｜tool▁call▁begin｜>function<｜tool▁sep｜>read_file\n```json\n'
                      '{"path": "a.py"}\n```<｜tool▁call▁end｜><｜tool▁calls▁end｜>', ""),
    ("deepseek_tags", 'x<｜tool▁call▁begin｜>read_file<｜tool▁sep｜>{"path": "a.py"}<｜tool▁call▁end｜>', "x"),
    ("mistral_tool_calls", 'Reading.[TOOL_CALLS][{"name": "read_file", "arguments": {"path": "a.py"}}]', "Reading."),
    ("mistral_tool_calls", '[TOOL_CALLS]read_file[ARGS]{"path": "a.py"}', ""),
    ("functools", 'functools[{"name": "read_file", "arguments": {"path": "a.py"}}]', ""),
    ("harmony", '<|channel|>commentary to=functions.read_file <|constrain|>json<|message|>{"path": "a.py"}<|call|>', ""),
])
def test_family_formats(fmt, text, expected_rest):
    calls, rest = parse_text_tool_calls(text, KNOWN, None, (fmt,))
    assert calls == [{"name": "read_file", "arguments": {"path": "a.py"}}]
    assert rest == expected_rest
    # without the family format the same text is not a call (today's behaviour), except the bare JSON form
    plain, _ = parse_text_tool_calls(text, KNOWN)
    assert plain == [] or fmt == "json_parameters"


def test_family_formats_only_recover_and_never_invent():
    default = '<tool_call>{"name": "search_code", "arguments": {"pattern": "x"}}</tool_call>'
    calls, _ = parse_text_tool_calls(default + '<|python_tag|>{"name": "read_file", "parameters": {}}', KNOWN, None,
                                     ("python_tag",))
    assert [c["name"] for c in calls] == ["search_code"]                    # the default parse wins, unchanged
    assert parse_text_tool_calls('<|python_tag|>{"name": "rm_rf", "parameters": {}}', KNOWN, None, ("python_tag",))[0] == []
    assert parse_text_tool_calls("```python\nimport os\nos.remove('x')\n```", KNOWN, None, ("tool_code",))[0] == []
    assert parse_text_tool_calls("```tool_code\nread_file(open('x'))\n```", KNOWN, None, ("tool_code",))[0] == []
    assert parse_text_tool_calls("just text", KNOWN, None, tuple(FAMILY_FORMATS))[0] == []
    every = {fmt for profile in F.PROFILES.values() for fmt in profile.extra_call_formats}
    assert every <= set(FAMILY_FORMATS)                                     # profiles name only real parsers


# --------------------------------------------------------------------------- #
# MULTI-TURN through the chat runner
# --------------------------------------------------------------------------- #

class Model:
    def __init__(self):
        self.calls: list[list[dict]] = []
        self.scripts: list[dict] = []

    def chat_stream(self, model, messages, tools=None, think=None, options=None, **kwargs):
        self.calls.append(json.loads(json.dumps(messages)))
        chunk = self.scripts.pop(0) if self.scripts else {"message": {"content": "Done."}, "done": True}

        async def stream():
            yield chunk
        return stream()

    async def chat(self, model, messages, tools=None, think=None, options=None, **kwargs):
        return {"content": ""}


def test_multi_turn_llama_family_hint_and_python_tag_recovery(services, tmp_path):
    from engine.agents.chat.runner import ChatRunner, ChatTurnRequest

    name = "llama3.1:8b"
    model = ModelInfo(name=name, capabilities=["tools"], context_length=16384, parameter_size="8B",
                      prompt_family="llama", architecture="llama")
    fake = Model()
    tools = [services.tools.get("read_file")]

    async def get_model(model_name):
        return model if model_name == name else None

    async def nothing(*args, **kwargs):
        return []

    async def options_for(*args, **kwargs):
        return {"num_ctx": 16384}

    async def select(*args, **kwargs):
        return list(tools)

    async def location():
        return SimpleNamespace(short=lambda: "")

    async def title(*args, **kwargs):
        return "Title"

    services.models.get = get_model
    services.models.list_models = nothing
    services.long_term_memory.search = nothing
    services.memory_planner.options_for = options_for
    services.tool_selector.select = select
    services.location.current = location
    services.title_generator.generate = title
    services.settings.memory.auto_extract = False
    services.recall = None
    services.skills = None
    services.lessons = None
    services.ollama.chat_stream = fake.chat_stream
    services.ollama.chat = fake.chat
    services.ollama.embed = nothing
    services.permissions.set_policy("read_file", "auto")
    runner = ChatRunner(services)
    conversation_id = services.conversations.create_conversation()["id"]
    workspace = chat_folder(services.settings.paths.workspace_dir, conversation_id, "workspace")
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "notes.txt").write_text("the secret word is pineapple\n", encoding="utf-8")

    async def scenario():
        fake.scripts = [
            {"message": {"content": '<|python_tag|>{"name": "read_file", "parameters": {"path": "notes.txt"}}'},
             "done": True},
            {"message": {"content": "The secret word is pineapple."}, "done": True},
        ]
        first = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message="What is the secret word in notes.txt?", model=name, language="en"))]
        before = len(fake.calls)
        fake.scripts = [{"message": {"content": "It was pineapple."}, "done": True}]
        second = [json.loads(sse[6:]) async for sse in runner.stream_turn(ChatTurnRequest(
            conversation_id=conversation_id, message="Repeat it, please.", model=name, language="en"))]
        await asyncio.gather(*runner._background, return_exceptions=True)
        return first, second, before

    first, second, before = asyncio.run(scenario())
    for events in (first, second):
        assert events[-1]["type"] == "done" and not [e for e in events if e["type"] == "error"]
    turn_one = fake.calls[:before]
    assert len(turn_one) >= 2
    # the python_tag call was recovered and run: its result reached the next request
    assert any("pineapple" in str(m.get("content")) and m.get("role") == "tool" for m in turn_one[1])
    # the hint lives in the note of the turn, never in the stable system prompt
    assert "[Model notes]" not in str(turn_one[0][0]["content"])
    assert any("[Model notes]" in str(m.get("content")) for m in turn_one[0][1:])
    # prefix contract within the turn
    assert all(turn_one[k][:len(turn_one[k - 1])] == turn_one[k - 1] for k in range(1, len(turn_one)))
    # second turn: same stable prompt, the hint again in its own note
    assert fake.calls[before][0] == turn_one[0][0]
    assert any("[Model notes]" in str(m.get("content")) for m in fake.calls[before][1:])
