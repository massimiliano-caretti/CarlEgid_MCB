"""
Fast apply (engine/coding/strategies/fast_apply.py): lazy-marker detection, validation of a merge, choice of the apply model and
the fallback inside edit_file / multi_edit / apply_patch / write_file / replace_symbol, with a fake apply model.
"""

import asyncio
from types import SimpleNamespace

import pytest

from engine.coding.strategies import fast_apply
from engine.coding.strategies.fast_apply import (
    ApplyModel, ApplyRequest, choose_apply_model, edit_request, extract_file, find_lazy_markers, is_lazy_marker,
    sketch_request, validate_merge,
)
from engine.llm.catalogue.model_registry import ModelInfo

SOURCE = ("import os\n\n\ndef load(path):\n    with open(path) as handle:\n        return handle.read()\n\n\n"
          "def size(path):\n    return os.path.getsize(path)\n\n\ndef total(paths):\n    return sum(size(p) for p in paths)\n")


def run(coro):
    return asyncio.run(coro)


# --------------------------------------------------------------------------- #
# Lazy markers
# --------------------------------------------------------------------------- #

@pytest.mark.parametrize("line", ["# ... existing code ...", "    // ... rest of the code ...", "/* ... */", "# ...",
                                  "<!-- ... existing markup ... -->", "# rest of the file unchanged",
                                  "// existing methods remain the same", "# ... (unchanged)", "{/* ... */}"])
def test_lazy_markers_are_detected(line):
    assert is_lazy_marker(line)


@pytest.mark.parametrize("line", ["...", "x = 1  # ...", "# Loading...", 'print("...")', "# TODO: handle errors",
                                  "// wait for more data...", "pass", '"""..."""', "# keep the cache small"])
def test_ordinary_lines_are_not_markers(line):
    assert not is_lazy_marker(line)


def test_markers_already_in_the_original_and_prose_files_are_ignored():
    sketch = "def f():\n    # ... existing code ...\n    return 2\n"
    assert find_lazy_markers(sketch) == [(2, "# ... existing code ...")]
    assert find_lazy_markers(sketch, original="def f():\n    # ... existing code ...\n") == []
    assert find_lazy_markers(sketch, path="notes.md") == []


# --------------------------------------------------------------------------- #
# Validation and extraction
# --------------------------------------------------------------------------- #

def test_valid_merge_of_a_search_replace_edit_is_accepted():
    request = edit_request([("def size(path):\n    return os.path.getsize( path )",
                             "def size(path):\n    return os.stat(path).st_size")])
    merged = SOURCE.replace("return os.path.getsize(path)", "return os.stat(path).st_size")
    assert validate_merge(SOURCE, merged, request) is None


def test_merge_with_unrelated_deletion_or_invented_code_is_rejected():
    request = edit_request([("return os.path.getsize( path )", "return os.stat(path).st_size")])
    changed = SOURCE.replace("return os.path.getsize(path)", "return os.stat(path).st_size")
    deleted = changed.replace("def load(path):\n    with open(path) as handle:\n        return handle.read()\n", "")
    assert "removed lines" in validate_merge(SOURCE, deleted, request)
    invented = changed.replace("import os\n", "import os\nimport sys\nimport json\n")
    assert "added lines" in validate_merge(SOURCE, invented, request)
    assert validate_merge(SOURCE, SOURCE, request) == "no change"
    lazy = changed.replace("def total", "# ... existing code ...\ndef total")
    assert "placeholder" in validate_merge(SOURCE, lazy, request)


def test_sketch_merge_bounds_the_removed_lines():
    sketch = "import os\n\n# ... existing code ...\n\ndef total(paths):\n    return sum(map(size, paths))\n"
    request = sketch_request(sketch)
    good = SOURCE.replace("return sum(size(p) for p in paths)", "return sum(map(size, paths))")
    assert validate_merge(SOURCE, good, request) is None
    truncated = "import os\n\n\ndef total(paths):\n    return sum(map(size, paths))\n"
    assert validate_merge(SOURCE, truncated, request) is not None


def test_extract_file_takes_the_fenced_block_and_the_original_final_newline():
    assert extract_file("Here it is:\n```python\na = 1\nb = 2\n```\nDone.", "x\n") == "a = 1\nb = 2\n"
    assert extract_file("a = 1", "x") == "a = 1"


# --------------------------------------------------------------------------- #
# Choice of the apply model
# --------------------------------------------------------------------------- #

class FakeModels:
    def __init__(self, models):
        self.models = models

    async def list_models(self):
        return list(self.models)

    async def get(self, name):
        return next((m for m in self.models if m.name == name), None)


class FakeResidency:
    def __init__(self, resident=(), fits=()):
        self.resident, self.fits = set(resident), set(fits)

    async def is_resident(self, name):
        return name in self.resident

    async def fits_alongside(self, name):
        return name in self.fits or name in self.resident

    async def resident_options(self, name):
        return {"num_ctx": 32768}

    def invalidate(self):
        pass


def fake_services(mode="auto", models=(), residency=None):
    agent = SimpleNamespace(apply_model=mode, apply_model_max_lines=800, apply_model_timeout_s=5,
                            assist_small_max_b=16, assist_large_min_b=60)
    return SimpleNamespace(settings=SimpleNamespace(agent=agent), models=FakeModels(models), residency=residency)


MODELS = [
    ModelInfo("qwen3:32b", parameter_size="32B", size_bytes=20 * 10**9),
    ModelInfo("qwen2.5-coder:7b", parameter_size="7.6B", size_bytes=5 * 10**9),
    ModelInfo("qwen2.5-coder:1.5b", parameter_size="1.5B", size_bytes=1 * 10**9),
    ModelInfo("llama3.2:3b", parameter_size="3B", size_bytes=2 * 10**9),             # not a coder model
    ModelInfo("qwen3-coder:30b", parameter_size="30B", size_bytes=19 * 10**9),       # not much smaller than the main model
    ModelInfo("nomic-embed-code", parameter_size="0.1B", size_bytes=10**8),
]


def test_auto_picks_the_most_capable_small_coder_that_does_not_evict():
    everything = FakeResidency(fits={m.name for m in MODELS})
    choice = run(choose_apply_model(fake_services(models=MODELS, residency=everything), "qwen3:32b"))
    assert choice.name == "qwen2.5-coder:7b" and not choice.loaded
    tight = FakeResidency(fits={"qwen2.5-coder:1.5b"})
    assert run(choose_apply_model(fake_services(models=MODELS, residency=tight), "qwen3:32b")).name == "qwen2.5-coder:1.5b"
    resident = FakeResidency(resident={"qwen2.5-coder:1.5b"}, fits={"qwen2.5-coder:7b"})
    choice = run(choose_apply_model(fake_services(models=MODELS, residency=resident), "qwen3:32b"))
    assert choice.name == "qwen2.5-coder:1.5b" and choice.loaded and choice.options == {"num_ctx": 32768}
    assert run(choose_apply_model(fake_services(models=MODELS, residency=FakeResidency()), "qwen3:32b")) is None
    # Never the turn's own model, never a model more than half its size
    assert run(choose_apply_model(fake_services(models=MODELS, residency=everything), "qwen2.5-coder:7b")).name == \
        "qwen2.5-coder:1.5b"
    assert run(choose_apply_model(fake_services(models=MODELS, residency=everything), "qwen2.5-coder:1.5b")) is None


def test_off_and_a_named_model_that_is_not_installed():
    everything = FakeResidency(fits={m.name for m in MODELS})
    assert run(choose_apply_model(fake_services("off", MODELS, everything), "qwen3:32b")) is None
    assert run(choose_apply_model(fake_services("missing:1b", MODELS, everything), "qwen3:32b")) is None
    assert run(choose_apply_model(fake_services("llama3.2:3b", MODELS, everything), "qwen3:32b")).name == "llama3.2:3b"


def test_a_general_small_model_serves_only_with_apply_model_general_and_after_the_coders():
    """agent.apply_model_general: a general small instruct model is a candidate; coder-tuned ones still come first."""
    everything = FakeResidency(fits={m.name for m in MODELS})
    only_general = FakeResidency(fits={"llama3.2:3b"})
    # Default off: the general model is never a candidate (nothing fits -> no apply model)
    assert run(choose_apply_model(fake_services(models=MODELS, residency=only_general), "qwen3:32b")) is None
    general = fake_services(models=MODELS, residency=only_general)
    general.settings.agent.apply_model_general = True
    assert run(choose_apply_model(general, "qwen3:32b")).name == "llama3.2:3b"
    # With the coders fitting too, the coders win whatever their size; the general model is last
    general = fake_services(models=MODELS, residency=everything)
    general.settings.agent.apply_model_general = True
    assert run(choose_apply_model(general, "qwen3:32b")).name == "qwen2.5-coder:7b"
    assert [m.name for m in run(fast_apply._candidates(general, "qwen3:32b"))] == \
        ["qwen2.5-coder:7b", "qwen2.5-coder:1.5b", "llama3.2:3b"]
    # The 30B MoE coder as the main model: the general 4B-class model is accepted (half the size at most still holds)
    moe = fake_services(models=MODELS + [ModelInfo("qwen3.5:4b", parameter_size="4B", size_bytes=3 * 10**9)],
                        residency=FakeResidency(fits={"qwen3.5:4b"}))
    moe.settings.agent.apply_model_general = True
    assert run(choose_apply_model(moe, "qwen3-coder:30b")).name == "qwen3.5:4b"
    # Never the turn's own model, never a model above half its size, never an embedding model
    names = [m.name for m in run(fast_apply._candidates(moe, "qwen3.5:4b"))]
    assert "qwen3.5:4b" not in names and "qwen3-coder:30b" not in names and "nomic-embed-code" not in names


# --------------------------------------------------------------------------- #
# The edit tools with a fake apply model
# --------------------------------------------------------------------------- #

def make_context(services, project_root):
    from engine.tools.framework.base import ToolContext

    async def emit(event):
        pass

    services.settings.agent.edit_near_match = "off"              # the apply model, not the near-match apply, is under test
    services.settings.agent.edit_matching = "tolerant"           # edit_file / multi_edit call the apply model only so
    conversation = services.conversations.create_conversation()
    return ToolContext(conversation_id=conversation["id"], model_name="main:32b", services=services, emit=emit,
                       project_root=project_root)


@pytest.fixture()
def apply_model(services, monkeypatch):
    """A fake apply model: replies with what the test puts in `reply` (a function of the prompt) and records calls."""
    state = SimpleNamespace(reply=lambda prompt: "", calls=[])

    async def choose(services_, main_model):
        return ApplyModel("fake-coder:1.5b", {}, True)

    async def chat(model, messages, tools=None, think=None, options=None, **kwargs):
        state.calls.append((model, messages[0]["content"], options))
        return {"content": state.reply(messages[0]["content"])}

    monkeypatch.setattr(fast_apply, "choose_apply_model", choose)
    monkeypatch.setattr(services.ollama, "chat", chat)
    return state


def read(context, name):
    from engine.tools.files.files import ReadFileTool
    assert run(ReadFileTool().run({"path": name}, context)).ok


def test_edit_file_not_found_is_merged_by_the_apply_model(services, tmp_path, apply_model):
    from engine.tools.files.edit import EditFileTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    merged = SOURCE.replace("return os.path.getsize(path)", "return os.stat(path).st_size")
    apply_model.reply = lambda prompt: f"```python\n{merged}```"
    arguments = {"path": "m.py", "old_text": "def size(path):\n    return os.path.getsize(path=path)",
                 "new_text": "def size(path):\n    return os.stat(path).st_size"}
    result = run(EditFileTool().run(arguments, context))
    assert result.ok and result.output.startswith("Note: the text to replace was not found exactly")
    assert result.fast_applied == "fake-coder:1.5b"
    assert (tmp_path / "m.py").read_text() == merged
    prompt = apply_model.calls[0][1]
    assert "ORIGINAL FILE (m.py)" in prompt and "getsize(path=path)" in prompt
    assert apply_model.calls[0][2]["temperature"] == 0.0
    # The restore point of the turn covers the merged write
    assert any(p.name == "m.py" for p, _ in services.checkpoints.turn_changes(context.conversation_id))
    # exact matching (the default): the miss is an error, the apply model is never asked
    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    services.settings.agent.edit_matching = "exact"
    read(context, "m.py")
    calls = len(apply_model.calls)
    result = run(EditFileTool().run(arguments, context))
    assert not result.ok and "Closest lines 9-10" in result.output and len(apply_model.calls) == calls
    assert (tmp_path / "m.py").read_text() == SOURCE


def test_a_bad_merge_falls_back_to_the_normal_error(services, tmp_path, apply_model):
    from engine.tools.files.edit import EditFileTool, MultiEditTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    # The apply model also drops an unrelated function: rejected, nothing written
    apply_model.reply = lambda prompt: SOURCE.replace("return os.path.getsize(path)", "return 0").replace(
        "def load(path):\n    with open(path) as handle:\n        return handle.read()\n", "")
    result = run(EditFileTool().run({"path": "m.py", "old_text": "return os.path.getsize(p)", "new_text": "return 0"},
                                    context))
    assert not result.ok and "text to replace not found" in result.output
    assert (tmp_path / "m.py").read_text() == SOURCE
    # A syntax error in the merge: the edit guard refuses it, the normal error comes back
    apply_model.reply = lambda prompt: SOURCE.replace("return os.path.getsize(path)", "return 0 +")
    result = run(MultiEditTool().run({"path": "m.py", "edits": [{"old_text": "return os.path.getsize(p)",
                                                                  "new_text": "return 0 +"}]}, context))
    assert not result.ok and "edit 1 of 1" in result.output and (tmp_path / "m.py").read_text() == SOURCE
    # Errors that are not a missing match never reach the apply model
    calls = len(apply_model.calls)
    result = run(EditFileTool().run({"path": "m.py", "old_text": "path", "new_text": "p"}, context))
    assert not result.ok and "appears" in result.output and len(apply_model.calls) == calls


def test_write_file_refuses_a_lazy_sketch_without_an_apply_model(services, tmp_path):
    from engine.tools.files.files import WriteFileTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    sketch = "import os\n\n# ... existing code ...\n\ndef total(paths):\n    return sum(map(size, paths))\n"
    result = run(WriteFileTool().run({"path": "m.py", "content": sketch}, context))
    assert not result.ok and "placeholder lines" in result.output and "line 3" in result.output
    assert (tmp_path / "m.py").read_text() == SOURCE
    # A new file with a placeholder is refused too (it would be incomplete); complete content is written
    result = run(WriteFileTool().run({"path": "new.py", "content": "def f():\n    # ... rest of the code ...\n"}, context))
    assert not result.ok and not (tmp_path / "new.py").exists()
    assert run(WriteFileTool().run({"path": "new.py", "content": "def f():\n    return 1\n"}, context)).ok


def test_write_file_sketch_is_merged_by_the_apply_model(services, tmp_path, apply_model):
    from engine.tools.files.files import WriteFileTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    sketch = "import os\n\n# ... existing code ...\n\ndef total(paths):\n    return sum(map(size, paths))\n"
    merged = SOURCE.replace("return sum(size(p) for p in paths)", "return sum(map(size, paths))")
    apply_model.reply = lambda prompt: f"```\n{merged}```"
    result = run(WriteFileTool().run({"path": "m.py", "content": sketch}, context))
    assert result.ok and "placeholders for omitted code" in result.output and "+    return sum(map(size, paths))" in result.output
    assert (tmp_path / "m.py").read_text() == merged and result.fast_applied


def test_replace_symbol_sketch_only_changes_that_definition(services, tmp_path, apply_model):
    from engine.tools.files.symbol_edit import ReplaceSymbolTool

    source = ("class Store:\n    def __init__(self):\n        self.items = []\n        self.size = 0\n\n"
              "    def add(self, item):\n        self.items.append(item)\n        self.size += 1\n")
    (tmp_path / "s.py").write_text(source)
    context = make_context(services, tmp_path)
    read(context, "s.py")
    new_code = "def __init__(self):\n    # ... existing code ...\n    self.closed = False\n"
    merged = source.replace("        self.size = 0\n", "        self.size = 0\n        self.closed = False\n")
    apply_model.reply = lambda prompt: merged
    result = run(ReplaceSymbolTool().run({"path": "s.py", "symbol": "Store.__init__", "new_code": new_code}, context))
    assert result.ok and (tmp_path / "s.py").read_text() == merged
    # A merge that also touches another method is refused (only lines of the definition may change)
    read(context, "s.py")
    apply_model.reply = lambda prompt: merged.replace("        self.size += 1\n", "")
    result = run(ReplaceSymbolTool().run({"path": "s.py", "symbol": "Store.__init__",
                                          "new_code": "def __init__(self):\n    # ... existing code ...\n    self.n = 0\n"},
                                         context))
    assert not result.ok and "placeholder lines" in result.output and (tmp_path / "s.py").read_text() == merged


def test_apply_patch_mismatch_is_merged_for_one_file(services, tmp_path, apply_model):
    from engine.tools.files.patch import ApplyPatchTool

    (tmp_path / "m.py").write_text(SOURCE)
    context = make_context(services, tmp_path)
    read(context, "m.py")
    patch = ("--- a/m.py\n+++ b/m.py\n@@ -9,2 +9,2 @@\n def size(p):\n-    return os.path.getsize(p)\n"
             "+    return os.stat(path).st_size\n")
    merged = SOURCE.replace("return os.path.getsize(path)", "return os.stat(path).st_size")
    apply_model.reply = lambda prompt: merged
    result = run(ApplyPatchTool().run({"patch": patch}, context))
    assert result.ok and result.output.startswith("Note: the patch did not match the file") and result.fast_applied
    assert (tmp_path / "m.py").read_text() == merged
    # The merge is rejected when it changes something the patch does not mention
    read(context, "m.py")
    apply_model.reply = lambda prompt: merged.replace("import os", "import os, sys")
    again = run(ApplyPatchTool().run({"patch": patch.replace("getsize", "getsizes")}, context))
    assert not again.ok and "does not match the file" in again.output and (tmp_path / "m.py").read_text() == merged


def test_a_merged_edit_counts_as_a_failure_of_the_model_in_the_edit_statistics(services):
    from engine.coding.assist.edit_format import stats_for
    from engine.tools.framework.base import ToolResult

    recorded = SimpleNamespace(_services=services, _config=SimpleNamespace(coding=True, model=SimpleNamespace(name="m1")))
    merged = ToolResult("ok")
    merged.fast_applied = "fake-coder"
    import engine.agents.loop.tools as loop_tools
    loop_tools.ToolExecutionMixin._record_edit_outcome(recorded, "edit_file", merged)
    loop_tools.ToolExecutionMixin._record_edit_outcome(recorded, "edit_file", ToolResult("ok"))
    assert stats_for(services).counts("m1", ("edit_file",)) == (1, 1)


def test_request_texts_carry_the_lines_used_for_validation():
    request = edit_request([("a = 1", "a = 2"), ("b = 1", "b = 2")])
    assert "Edit 2: replace" in request.edit and request.old_text == "a = 1\nb = 1" and request.new_text == "a = 2\nb = 2"
    assert isinstance(sketch_request("x", "Store.add"), ApplyRequest) and "`Store.add`" in sketch_request("x", "Store.add").edit
