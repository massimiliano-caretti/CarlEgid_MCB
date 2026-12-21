"""
DESK-11's step format (engine/tools/desktop/plan_steps.py): every verb, the -> change, the lines that are not steps,
and the incremental reader that hands over a ```desk block's lines as soon as each newline arrives (pure: no desktop).
"""

from __future__ import annotations

import pytest

from engine.tools.desktop.plan_steps import MAX_WAIT_S, BadStep, LineReader, parse_line

GOOD = [
    ('click "Send"', dict(verb="click", label="Send")),
    ('click "Send" in "Mail" -> "Sent"', dict(verb="click", label="Send", window="Mail", consequence="Sent")),
    ("click 10 20", dict(verb="click", x=10, y=20)),
    ("double_click 5 6", dict(verb="double_click", x=5, y=6)),
    ('right-click "File"', dict(verb="right_click", label="File")),
    ('type "ciao \\"a\\""', dict(verb="type", text='ciao "a"', label="")),
    ('type "riga 1\\nriga 2" into "Corpo"', dict(verb="type", text="riga 1\nriga 2", label="Corpo")),
    ("key ctrl+shift+t", dict(verb="key", keys="ctrl+shift+t")),
    ("press Return -> \"Saved\"", dict(verb="key", keys="Return", consequence="Saved")),
    ("open https://example.org/a?b=1", dict(verb="open", target="https://example.org/a?b=1")),
    ('open "/home/me/My Docs"', dict(verb="open", target="/home/me/My Docs")),
    ('wait "Ready" 3', dict(verb="wait", label="Ready", seconds=3.0)),
    ('wait "Ready" 999', dict(verb="wait", seconds=MAX_WAIT_S)),
    ('expect "Sent: 1"', dict(verb="expect", label="Sent: 1", text="")),
    ('expect "Search" = "invoice"', dict(verb="expect", label="Search", text="invoice")),
    ("done", dict(verb="done")),
    ('1. click "A"', dict(verb="click", label="A")),
    ('- click "A"', dict(verb="click", label="A")),
]

BAD = ["foo", "click Send", "click 1", 'click "A" on "B"', "done now", 'type "x" in "A"', "key", "key ctrl s",
       "open example.org", 'wait "A" soon', 'expect "A" "B"', 'expect "A" -> "B"', 'click "A" -> B', 'click ""',
       'type "', 'click "A" ->']


@pytest.mark.parametrize("line,fields", GOOD)
def test_a_step_line_parses(line, fields):
    step = parse_line(line, 4)
    assert step.index == 4
    for key, value in fields.items():
        assert getattr(step, key) == value, (line, key)


@pytest.mark.parametrize("line", BAD)
def test_a_line_that_is_not_a_step_is_refused(line):
    with pytest.raises(BadStep):
        parse_line(line)


def test_the_typed_text_is_never_kept_in_the_line_written_down():
    step = parse_line('type "my secret note" into "Body"')
    assert "secret" not in step.line and "secret" not in step.words() and step.text == "my secret note"


def test_the_reader_hands_over_each_line_of_the_block_as_soon_as_it_is_complete():
    reader = LineReader()
    assert reader.feed("Ecco il piano:\n```de") == []
    assert reader.feed("sk\nclick \"A\"\nty") == ['click "A"']                  # the next line is still being written
    assert reader.opened and reader.feed("pe \"x\"\n\n# a comment\n``") == ['type "x"']
    assert reader.feed("`\nclick \"B\"\n") == []                                 # after the block: the model's words
    assert reader.closed and reader.end(True) == []


def test_the_last_line_counts_only_when_the_reply_was_not_cut():
    reader = LineReader()
    reader.feed("```desk\nclick \"A\"\ndone")
    assert reader.end(complete=False) == []
    reader = LineReader()
    reader.feed("```desk\nclick \"A\"\ndone")
    assert reader.end(complete=True) == ["done"]


def test_text_without_a_block_gives_no_step():
    reader = LineReader()
    assert reader.feed('click "Send"\nkey Return\n') == [] and not reader.opened
