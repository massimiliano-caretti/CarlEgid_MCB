"""<think> written in the answer goes to the thinking field (live 2026-10-24: lfm2.5:8b's English reasoning shown
and saved as the answer, the Italian reply after it)."""

from __future__ import annotations

import random

from engine.llm.backends.think_tags import ThinkSplitter, split_chunk, split_message

ANSWER = "\n<think>\nWe need to respond in Italian.\n</think>\nNon ho eseguito ulteriori operazioni."


def _streamed(text: str, cuts: list[int]) -> tuple[str, str]:
    splitter, thinking, content, last = ThinkSplitter(), "", "", 0
    for cut in [*cuts, len(text)]:
        t, c = splitter.feed(text[last:cut])
        thinking, content, last = thinking + t, content + c, cut
    t, c = splitter.flush()
    return thinking + t, content + c


def test_every_way_of_cutting_the_stream_gives_the_same_split():
    rng = random.Random(7)
    for _ in range(300):
        cuts = sorted(rng.sample(range(1, len(ANSWER)), rng.randint(1, 12)))
        assert _streamed(ANSWER, cuts) == ("\nWe need to respond in Italian.\n", "Non ho eseguito ulteriori operazioni.")
    assert _streamed(ANSWER, list(range(1, len(ANSWER)))) == _streamed(ANSWER, [])


def test_only_a_block_that_opens_the_answer_is_reasoning():
    for text in ("Usa il tag <think> nel prompt", "<table>1</table>", "<t", "  ciao", ""):
        assert _streamed(text, list(range(1, len(text)))) == ("", text)


def test_an_unclosed_block_is_all_reasoning():
    assert _streamed("<think>still going", [3, 9]) == ("still going", "")


def test_ollama_chunks_and_whole_messages():
    splitter = ThinkSplitter()
    chunks = [{"message": {"content": "<think>ab"}}, {"message": {"content": "c</thi"}},
              {"message": {"content": "nk>Ciao"}}, {"message": {"content": ""}, "done": True}]
    out = [split_chunk(splitter, chunk)["message"] for chunk in chunks]
    assert "".join(m.get("thinking", "") for m in out) == "abc" and "".join(m["content"] for m in out) == "Ciao"
    assert split_message({"content": ANSWER})["content"] == "Non ho eseguito ulteriori operazioni."
    assert split_message({"content": "plain", "thinking": "x"}) == {"content": "plain", "thinking": "x"}


def test_a_saved_answer_goes_back_to_the_model_without_its_reasoning():
    from engine.llm.catalogue.model_registry import ModelInfo
    from engine.llm.context.context_builder import ContextBuilder

    model = ModelInfo(name="lfm2.5:8b")
    message = ContextBuilder._convert_assistant({"content": ANSWER}, model)
    assert message == {"role": "assistant", "content": "Non ho eseguito ulteriori operazioni."}
