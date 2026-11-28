"""
TODO I1: sampling profile per model family, thinking per role, template audit at load time
(engine/llm/catalogue/model_families.py, agent.family_sampling: off by default).

  - off (default): agent.coding_options sent unchanged, think decisions unchanged (byte-identical requests);
  - on: the vendor's recommended sampling replaces the sampling keys of coding_options (other keys stay), a model
    without a vendor row keeps coding_options, user overrides (model name, then family) win;
  - thinking per role: editor steps of an adaptive Qwen turn do not think, planning steps still do;
  - template audit: a "tools" template without the family's native markers is flagged (and logged) at load time;
  - MULTI-TURN through the real ChatRunner: two coding turns, options of every coding request.
"""

from __future__ import annotations

import asyncio
import logging
from types import SimpleNamespace

import pytest

from engine.agents.loop import adaptive_thinking as at
from engine.llm.catalogue import model_families as F
from engine.llm.catalogue.model_registry import ModelInfo, ModelRegistry

CODING = {"temperature": 0.5, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05, "num_predict": 4096}


def settings(mode="off", overrides=None):
    return SimpleNamespace(agent=SimpleNamespace(family_sampling=mode, family_sampling_overrides=overrides or {},
                                                 model_profiles="auto"))


def model(name, family=None, **kwargs):
    return ModelInfo(name=name, capabilities=kwargs.pop("capabilities", ["tools"]), prompt_family=family, **kwargs)


# --------------------------------------------------------------------------- #
# Sampling
# --------------------------------------------------------------------------- #

def test_off_by_default_keeps_coding_options_exactly(isolated_settings):
    assert isolated_settings.agent.family_sampling == "off" and isolated_settings.agent.family_sampling_overrides == {}
    for name in ("qwen3-coder:30b", "gpt-oss:20b", "devstral:24b", "mystery:7b"):
        assert F.coding_sampling(CODING, model(name), isolated_settings) == CODING
        assert F.editor_thinking(model(name), isolated_settings) is None
    assert F.coding_sampling(CODING, model("gpt-oss:20b"), None) == CODING
    assert not F.sampling_enabled(settings(False)) and F.sampling_enabled(settings(True))


@pytest.mark.parametrize("name, expected", [
    ("qwen3-coder:30b", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "repeat_penalty": 1.05}),
    ("qwen3:8b", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0}),
    ("qwen3.5:4b", {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0}),
    ("gpt-oss:20b", {"temperature": 1.0, "top_p": 1.0, "top_k": 0}),
    ("devstral:24b", {"temperature": 0.15}),
    ("magistral:24b", {"temperature": 0.7, "top_p": 0.95}),
    ("llama3.1:8b", {"temperature": 0.6, "top_p": 0.9}),
    ("gemma3:12b", {"temperature": 1.0, "top_k": 64, "top_p": 0.95, "min_p": 0.0}),
    ("deepseek-r1:8b", {"temperature": 0.6, "top_p": 0.95}),
])
def test_on_uses_the_vendor_sampling_and_keeps_other_keys(name, expected):
    options = F.coding_sampling(CODING, model(name), settings("on"))
    assert options == {"num_predict": 4096, **expected}            # coding sampling keys replaced as a whole
    _, source = F.family_sampling(model(name), settings("on"))
    assert source                                                     # every row cites where it comes from


@pytest.mark.parametrize("name", ["mystery:7b", "codestral:22b", "codellama:13b", "deepseek-coder-v2:16b",
                                  "phi4:14b"])
def test_on_without_a_vendor_row_keeps_coding_options(name):
    assert F.coding_sampling(CODING, model(name), settings("on")) == CODING


def test_every_sampling_row_cites_its_source():
    for family, rows in F.SAMPLING.items():
        assert family in F.PROFILES
        for pattern, options, source in rows:
            assert options and set(options) <= set(F.SAMPLING_KEYS) and len(source) > 10


def test_overrides_by_model_name_then_family():
    overrides = {"qwen": {"temperature": 0.3}, "qwen3-coder:30b": {"temperature": 0.2, "top_p": 0.9}}
    on = settings("on", overrides)
    assert F.coding_sampling(CODING, model("qwen3-coder:30b"), on) == {"num_predict": 4096, "temperature": 0.2,
                                                                       "top_p": 0.9}
    assert F.coding_sampling(CODING, model("qwen3:8b"), on) == {"num_predict": 4096, "temperature": 0.3}
    # A family without a vendor row can get one from the user
    assert F.coding_sampling(CODING, model("mystery:7b", "phi"), settings("on", {"phi": {"temperature": 0.1}})) \
        == {"num_predict": 4096, "temperature": 0.1}


# --------------------------------------------------------------------------- #
# Thinking per role
# --------------------------------------------------------------------------- #

def test_editor_thinking_only_with_the_setting_and_the_family():
    assert F.editor_thinking(model("qwen3:8b"), settings("on")) is False
    assert F.editor_thinking(model("llama3.1:8b"), settings("on")) is None
    assert F.editor_thinking(model("qwen3:8b"), settings("off")) is None


def test_for_role_keeps_planning_steps_and_user_choices():
    failing = at.StepOutcome(tools=[("run_tests", False)])
    adaptive = at.decide(at.ADAPTIVE, failing)
    assert adaptive.think is True
    editor = at.for_role(adaptive, failing, False)
    assert editor.think is False and "editor steps" in editor.reason and editor.mode == at.ADAPTIVE
    # planning role: first step and the step after a strategy reset keep thinking
    for outcome in (at.StepOutcome(first_step=True), at.StepOutcome(strategy_reset=True)):
        decision = at.decide(at.ADAPTIVE, outcome)
        assert at.for_role(decision, outcome, False) is decision and decision.think is True
    # the user's choice (always / never / no capability) and the setting off: unchanged
    for mode in (at.ALWAYS, at.NEVER, None):
        decision = at.decide(mode, failing)
        assert at.for_role(decision, failing, False) is decision
    assert at.for_role(adaptive, failing, None) is adaptive


# --------------------------------------------------------------------------- #
# Template audit at load time
# --------------------------------------------------------------------------- #

def test_audit_template():
    assert F.audit_template("qwen", "{{ .Tools }} <tool_call>{...}</tool_call>", ["tools"]) == F.AUDIT_OK
    assert F.audit_template("qwen", "{{ .Tools }} plain json", ["tools"]) == F.AUDIT_NOT_NATIVE
    # Recent Ollama: the template is only "{{ .Prompt }}" and a built-in renderer/parser does the native format
    modelfile = "FROM /x.gguf\nTEMPLATE {{ .Prompt }}\nRENDERER qwen3-coder\nPARSER qwen3-coder\n"
    assert F.audit_template("qwen", "{{ .Prompt }}", ["tools"], modelfile) == F.AUDIT_OK
    assert F.audit_template("qwen", "{{ .Prompt }}", ["tools"], "FROM /x.gguf\n") == F.AUDIT_NOT_NATIVE
    assert F.audit_template("qwen", "<|im_start|>", ["completion"]) == F.AUDIT_NO_TOOLS
    assert F.audit_template("generic", "{{ .Tools }}", ["tools"]) == F.AUDIT_UNKNOWN
    assert F.audit_template("mistral", "[AVAILABLE_TOOLS] [TOOL_CALLS]", ["tools"]) == F.AUDIT_OK
    assert F.audit_template("gpt-oss", "<|start|>assistant<|channel|>commentary to=functions.x", ["tools"]) == F.AUDIT_OK


def test_registry_audits_the_template_at_load_and_warns(tmp_path, caplog):
    class Client:
        def __init__(self, template):
            self.template = template

        async def show_model(self, name):
            return {"capabilities": ["completion", "tools"], "template": self.template,
                    "model_info": {"general.architecture": "qwen3"}}

    good = asyncio.run(ModelRegistry(Client("<|im_start|>{{ .Tools }}<tool_call>"), tmp_path)._describe_ollama_model(
        {"name": "qwen3:8b"}))
    assert good.template_audit == F.AUDIT_OK and good.to_dict()["template_audit"] == F.AUDIT_OK
    with caplog.at_level(logging.WARNING, logger="engine.llm.catalogue.model_registry"):
        bad = asyncio.run(ModelRegistry(Client("<|im_start|>{{ .Tools }} answer with JSON"), tmp_path)
                          ._describe_ollama_model({"name": "custom-qwen:7b"}))
    assert bad.template_audit == F.AUDIT_NOT_NATIVE
    assert any("native tool-call format" in record.getMessage() for record in caplog.records)


# --------------------------------------------------------------------------- #
# Multi-turn through the real ChatRunner
# --------------------------------------------------------------------------- #

def run_two_coding_turns(services, tmp_path, name, family=None):
    """Two coding turns of the scripted model; the options of every streamed request."""
    from engine.agents.chat.runner import ChatTurnRequest
    from tests.unit.agents.strategy.test_requirements_attempts import drain
    from tests.unit.agents.chat.test_workflow_examples import FIRST, MODEL, SECOND, make_project, runner_with_small_model

    project = make_project(tmp_path / name)
    runner, fake, _ = runner_with_small_model(services, project, enabled=False)
    original_get = services.models.get

    async def get_model(model_name):
        info = await original_get(model_name)
        if info is not None and family:
            info.prompt_family = family
        return info

    services.models.get = get_model
    sent: list[dict] = []
    stream = fake.chat_stream

    def recording_stream(model_name, messages, tools=None, think=None, options=None, **kwargs):
        sent.append({"options": dict(options or {}), "think": think})
        return stream(model_name, messages, tools=tools, think=think, options=options, **kwargs)

    services.ollama.chat_stream = recording_stream

    async def scenario():
        conversation = services.conversations.create_conversation(model=MODEL)
        services.conversations.update_conversation(conversation["id"], code_folder=str(project))
        services.permissions.set_full_access(conversation["id"], True)
        for message in (FIRST, SECOND):
            await drain(runner.stream_turn(ChatTurnRequest(conversation_id=conversation["id"], message=message,
                                                           model=MODEL, language="en")))
        await asyncio.gather(*runner._background, return_exceptions=True)

    asyncio.run(scenario())
    return sent


SAMPLING_SENT = ("temperature", "top_p", "top_k", "min_p", "repeat_penalty")


def sampling_of(options):
    return {key: options[key] for key in SAMPLING_SENT if key in options}


def test_two_turns_off_sends_coding_options_and_on_sends_the_family_sampling(services, tmp_path):
    coding = dict(services.settings.agent.coding_options)
    expected_off = {key: coding[key] for key in SAMPLING_SENT if key in coding}

    off = run_two_coding_turns(services, tmp_path, "off", family="gpt-oss")
    assert len(off) >= 2
    assert all(sampling_of(r["options"]) == expected_off for r in off)          # exactly today's sampling

    services.settings.agent.family_sampling = "on"
    on = run_two_coding_turns(services, tmp_path, "on", family="gpt-oss")
    assert len(on) == len(off)
    assert all(sampling_of(r["options"]) == {"temperature": 1.0, "top_p": 1.0, "top_k": 0} for r in on)
    # Everything else in the options is the same as with the setting off
    strip = [{k: v for k, v in r["options"].items() if k not in SAMPLING_SENT} for r in off]
    assert strip == [{k: v for k, v in r["options"].items() if k not in SAMPLING_SENT} for r in on]

    # An unknown family keeps coding_options even with the setting on
    unknown = run_two_coding_turns(services, tmp_path, "unknown")
    assert all(sampling_of(r["options"]) == expected_off for r in unknown)
