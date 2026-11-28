"""
Speculative decoding of the llama-server backend (engine/llm/backends/llamacpp.py): detection of the options from
`llama-server --help`, flag construction (draft model, prompt-lookup n-grams, off), and the Ollama check (reported
only). Nothing is started: help texts are fixtures and Ollama is a stub.
"""

from __future__ import annotations

import asyncio
import os
import stat
from dataclasses import replace

from engine.core.settings import LlamaCppSettings
from engine.llm.backends import llamacpp as lb

NEW_HELP = """
-m,    --model FNAME                    model path
-md,   --model-draft FNAME              draft model for speculative decoding (default: unused)
--draft-max, --draft, --draft-n N       number of tokens to draft for speculative decoding (default: 16)
--draft-min, --draft-n-min N            minimum number of draft tokens to use for speculative decoding
--spec-type [none|ngram-cache|ngram-simple|ngram-map-k|ngram-map-k4v|ngram-mod]
                                        type of speculative decoding to use when no draft model is provided
                                        (default: none)
--spec-ngram-size-n N                   ngram size N for ngram-simple/ngram-map speculative decoding
-fa,   --flash-attn [on|off|auto]       set Flash Attention use
"""
SIMPLE_ONLY_HELP = """
--spec-type TYPE    speculative decoding type: 'none', 'ngram-simple'
--draft-max N       tokens to draft
"""
DRAFT_ONLY_HELP = """
-md, --model-draft FNAME   draft model for speculative decoding
--draft-max N              tokens to draft
"""
# llama.cpp b11537 (verbatim lines): --draft-max is still listed, only to say it was removed (I218 P1-2)
CURRENT_HELP = """
--spec-draft-n-max N                    number of tokens to draft for speculative decoding (default: 3)
--spec-draft-model, -md, --model-draft FNAME
                                        draft model for speculative decoding (default: unused)
--spec-type none,draft-simple,draft-eagle3,draft-mtp,draft-dflash,draft-dspark,ngram-simple,ngram-map-k,ngram-map-k4v,ngram-mod,ngram-cache
                                        type of speculative decoding to use when no draft model is provided
--spec-ngram-mod-n-max N                maximum number of ngram tokens to use for ngram-based speculative
--spec-ngram-simple-size-m N            ngram size M for ngram-simple speculative decoding, length of draft
--draft, --draft-n, --draft-max N       the argument has been removed. use --spec-draft-n-max or
                                        --spec-ngram-mod-n-max
--draft-min, --draft-n-min N            the argument has been removed. use --spec-draft-n-min or
"""
OLD_HELP = """
-m, --model FNAME   model path
-c, --ctx-size N    size of the prompt context
"""


def test_help_parsing_lists_the_spec_types():
    features = lb.parse_help(NEW_HELP)
    assert features.spec_types == ("none", "ngram-cache", "ngram-simple", "ngram-map-k", "ngram-map-k4v", "ngram-mod")
    assert features.has("--model-draft") and features.has("--draft-max")
    assert lb.parse_help(SIMPLE_ONLY_HELP).spec_types == ("none", "ngram-simple")
    assert lb.parse_help(OLD_HELP).spec_types == ()
    assert lb.parse_help(DRAFT_ONLY_HELP).spec_types == ()


def test_ngram_speculation_prefers_the_best_listed_type():
    assert lb.speculation_args(lb.parse_help(NEW_HELP)) == ["--spec-type", "ngram-mod"]
    assert lb.speculation_args(lb.parse_help(SIMPLE_ONLY_HELP), draft_max=8) == [
        "--spec-type", "ngram-simple", "--draft-max", "8"]
    unknown_ngram = lb.ServerFeatures({"--spec-type"}, spec_types=("none", "ngram-future"))
    assert lb.speculation_args(unknown_ngram) == ["--spec-type", "ngram-future"]


def test_draft_model_when_configured_and_supported():
    assert lb.speculation_args(lb.parse_help(NEW_HELP), draft_path="/m/draft.gguf") == ["--model-draft", "/m/draft.gguf"]
    assert lb.speculation_args(lb.parse_help(DRAFT_ONLY_HELP), draft_path="/d.gguf", draft_max=4) == [
        "--model-draft", "/d.gguf", "--draft-max", "4"]
    # a build without --model-draft: the draft is ignored, n-grams when listed
    assert lb.speculation_args(lb.parse_help(SIMPLE_ONLY_HELP), draft_path="/d.gguf") == ["--spec-type", "ngram-simple"]


def test_nothing_when_off_or_unsupported():
    assert lb.speculation_args(lb.parse_help(NEW_HELP), mode="off") == []
    assert lb.speculation_args(lb.parse_help(OLD_HELP)) == []
    assert lb.speculation_args(lb.parse_help(DRAFT_ONLY_HELP)) == []          # no draft configured, no n-gram type


def test_flags_appended_to_the_server_command():
    profile = lb.ModelProfile(name="m", gguf_path="/x", block_count=8, expert_count=8)
    features = lb.parse_help(NEW_HELP)
    args = lb.build_server_args("bin", profile, host="h", port=1, context=2048, cpu_moe_layers=3, features=features,
                                speculation=lb.speculation_args(features), extra_args=["--custom"])
    assert args[args.index("--spec-type") + 1] == "ngram-mod" and args[-1] == "--custom"
    plain = lb.build_server_args("bin", profile, host="h", port=1, context=2048, cpu_moe_layers=3, features=features)
    assert "--spec-type" not in plain


class StubOllama:
    def __init__(self, shows):
        self.shows = shows

    async def show_model(self, model):
        return self.shows[model]


def backend(tmp_path, ollama=None, which=lambda name: None, **overrides):
    settings = replace(LlamaCppSettings(), **overrides)
    return lb.LlamaCppBackend(settings, ollama or StubOllama({}), tmp_path / "data", which=which)


def test_backend_resolves_the_draft_model(tmp_path):
    draft = tmp_path / "draft.gguf"
    draft.write_bytes(b"GGUF")
    features = lb.parse_help(NEW_HELP)
    by_path = backend(tmp_path, draft_model=str(draft), draft_max=6)
    assert asyncio.run(by_path.speculation(features)) == ["--model-draft", str(draft), "--draft-max", "6"]
    blob = tmp_path / "blobs" / "sha256-d"
    blob.parent.mkdir()
    blob.write_bytes(b"GGUF")
    by_name = backend(tmp_path, StubOllama({"qwen3:0.6b": {"modelfile": f"FROM {blob}\n", "model_info": {}}}),
                      draft_model="qwen3:0.6b")
    assert asyncio.run(by_name.speculation(features)) == ["--model-draft", str(blob)]
    missing = backend(tmp_path, draft_model=str(tmp_path / "nope.gguf"))
    assert asyncio.run(missing.speculation(features)) == ["--spec-type", "ngram-mod"]     # falls back to n-grams
    assert asyncio.run(backend(tmp_path, speculative="off").speculation(features)) == []
    assert asyncio.run(backend(tmp_path).speculation(features)) == ["--spec-type", "ngram-mod"]   # default: auto


def test_ollama_speculation_is_detected_never_assumed(tmp_path):
    assert lb.ollama_speculation_options("OLLAMA_HOST  ip\nOLLAMA_KV_CACHE_TYPE  type\nOLLAMA_FLASH_ATTENTION x\n") == []
    assert lb.ollama_speculation_options("OLLAMA_DRAFT_MODEL  model for speculative decoding\n") == ["OLLAMA_DRAFT_MODEL"]
    # a fake `ollama` binary whose serve --help lists no speculation option
    fake = tmp_path / "ollama"
    fake.write_text("#!/bin/sh\necho 'Environment Variables:'\necho '  OLLAMA_HOST  address'\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    detected = backend(tmp_path, which=lambda name: str(fake) if name == "ollama" else None)
    assert asyncio.run(detected.ollama_speculation()) == []
    lister = tmp_path / "ollama2"
    lister.write_text("#!/bin/sh\necho '  OLLAMA_SPECULATIVE_NGRAM  prompt lookup'\n")
    lister.chmod(lister.stat().st_mode | stat.S_IEXEC)
    assert asyncio.run(backend(tmp_path, which=lambda name: str(lister)).ollama_speculation()) == ["OLLAMA_SPECULATIVE_NGRAM"]
    assert asyncio.run(backend(tmp_path).ollama_speculation()) == []          # no ollama binary: nothing


def test_status_reports_speculation(tmp_path):
    binary = tmp_path / "llama-server"
    binary.write_text("#!/bin/sh\ncat <<'EOF'\n" + NEW_HELP + "\nEOF\n")
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    status = asyncio.run(backend(tmp_path, binary=str(binary)).status([]))
    assert status["speculation"] == {"mode": "auto", "server": ["--spec-type", "ngram-mod"], "ollama": []}
    assert os.access(binary, os.X_OK)


def test_current_builds_never_get_a_removed_option():
    """b11537 exits at once on --draft-max ("the argument has been removed"): the llama.cpp backend never started."""
    features = lb.parse_help(CURRENT_HELP)
    assert not features.has("--draft-max") and not features.has("--draft-min") and not features.has("--draft")
    assert features.has("--spec-draft-n-max") and features.has("--model-draft")
    assert features.has("--spec-ngram-mod-n-max")                    # named in a removal note, and listed itself
    assert lb.speculation_args(features, draft_max=8) == ["--spec-type", "ngram-mod", "--spec-ngram-mod-n-max", "8"]
    assert lb.speculation_args(features, draft_path="/d.gguf", draft_max=8) == [
        "--model-draft", "/d.gguf", "--spec-draft-n-max", "8"]
    assert lb.speculation_args(features) == ["--spec-type", "ngram-mod"]  # draft_max 0: the build's default


def test_a_kind_without_its_own_limit_on_a_current_build_gets_none():
    features = lb.ServerFeatures({"--spec-type", "--spec-draft-n-max"}, spec_types=("ngram-cache",))
    assert lb.speculation_args(features, draft_max=8) == ["--spec-type", "ngram-cache"]
