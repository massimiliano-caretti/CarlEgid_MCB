"""A call written as text is held back from the streamed answer (engine/agents/loop/text_call_mask.py)."""

from engine.agents.loop.text_call_mask import TextCallMask


def _stream(pieces):
    mask = TextCallMask()
    return "".join(mask.feed(piece) for piece in pieces), mask


def test_prose_before_a_call_streams_and_the_call_is_held():
    shown, mask = _stream(["Leggo il file", ".\n<tool", "_call>{\"name\": ", "\"read_file\"}</tool_call>"])
    assert shown == "Leggo il file.\n" and mask.held
    assert mask.release() == '<tool_call>{"name": "read_file"}</tool_call>'


def test_a_marker_split_over_pieces_is_caught():
    shown, mask = _stream(["ok <", "func", "tion=read_file>", "<parameter=path>a.py"])
    assert shown == "ok " and mask.held


def test_plain_text_with_angle_brackets_is_never_lost():
    shown, mask = _stream(["if a <", " b and c > d:", " return <"])
    assert not mask.held and shown + mask.release() == "if a < b and c > d: return <"
