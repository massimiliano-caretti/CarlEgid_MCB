"""An answer taken out of the model's sight (stats "out_of_context") stays in the chat and never reaches the model."""

from __future__ import annotations

from types import SimpleNamespace

from engine.llm.context.context_builder.builder import OUT_OF_CONTEXT, ContextBuilder


def test_an_out_of_context_answer_is_never_converted():
    model = SimpleNamespace(has_tools=True)
    kept = {"role": "assistant", "content": "Buon viaggio!"}
    hidden = {"role": "assistant", "content": "Sì, siamo già arrivati a Roma.", "stats": {OUT_OF_CONTEXT: True}}
    assert ContextBuilder._convert_assistant(kept, model) == {"role": "assistant", "content": "Buon viaggio!"}
    assert ContextBuilder._convert_assistant(hidden, model) is None
