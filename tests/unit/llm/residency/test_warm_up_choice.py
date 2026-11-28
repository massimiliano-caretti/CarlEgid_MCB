"""The warm-up loads the model the first turn will use (live 2026-11-06 17:07: 4b warmed, 9b used, 14 s lost)."""

from types import SimpleNamespace

from engine.app.warm_up import warm_up_model_name


def _services(conversation="", default="qwen3.5:4b", fast="qwen3.5:4b"):
    return SimpleNamespace(settings=SimpleNamespace(router=SimpleNamespace(conversation_model=conversation,
                                                                           fast_model=fast),
                                                    ollama=SimpleNamespace(default_model=default)))


def test_the_personal_conversation_model_is_warmed_when_set():
    assert warm_up_model_name(_services("qwen3.5:9b")) == "qwen3.5:9b"


def test_without_one_the_default_model_as_before():
    assert warm_up_model_name(_services("")) == "qwen3.5:4b"
    assert warm_up_model_name(_services("", default="auto", fast="qwen3-vl:8b")) == "qwen3-vl:8b"
