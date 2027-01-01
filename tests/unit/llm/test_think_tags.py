"""
The reasoning never written (engine/llm/backends/think_tags.py closed/learn): a model that reasons with think false
gets its answer begun as an empty reasoning block, only on calls without tools or format.
"""


def test_a_model_that_reasons_anyway_gets_its_answer_begun_closed():
    from engine.llm.backends import think_tags

    messages = [{"role": "user", "content": "Ciao"}]
    assert think_tags.closed("m-closed", messages, None, False) == messages          # not seen reasoning yet
    think_tags.learn("m-closed", True, "<think>x</think>ok")                         # think asked: its right
    assert think_tags.closed("m-closed", messages, None, False) == messages
    think_tags.learn("m-closed", False, "  <think>We need to answer</think>Ciao!")
    assert think_tags.closed("m-closed", messages, None, False) == [*messages, think_tags.CLOSED]
    assert think_tags.closed("m-closed", messages, [{"type": "function"}], False) == messages   # tools: never
    assert think_tags.closed("m-closed", messages, None, False, format="json") == messages
    assert think_tags.closed("m-closed", messages, None, None) == messages
    prefilled = [*messages, {"role": "assistant", "content": "Ci"}]
    assert think_tags.closed("m-closed", prefilled, None, False) == prefilled


def test_tools_described_in_the_text_get_no_prefill():
    from engine.llm.backends import think_tags

    think_tags.learn("m-text", False, "<think>x</think>ok")
    messages = [{"role": "system", "content": 'Call a tool so: <tool_call>{"name": "X"}</tool_call>'},
                {"role": "user", "content": "Ciao"}]
    assert think_tags.closed("m-text", messages, None, False) == messages


def test_a_streamed_answer_that_reasons_anyway_teaches_the_prefill_too():
    from engine.llm.backends import think_tags

    splitter = think_tags.ThinkSplitter("streamed-model", False)
    assert splitter.feed("<think>hm") == ("hm", "")
    assert think_tags.closed("streamed-model", [{"role": "user", "content": "ciao"}], None, False)[-1] == think_tags.CLOSED
    think_tags.ThinkSplitter("asked-to-think", True).feed("<think>hm")
    assert "asked-to-think" not in think_tags._REASONS_ANYWAY
