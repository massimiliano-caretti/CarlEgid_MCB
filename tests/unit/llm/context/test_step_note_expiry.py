"""Step notes that restate a status: only the latest of a kind survives a compaction (agent.step_note_expiry)."""

from engine.llm.context.context_builder.window import WindowState, expired_step_notes, render_window


def _note(seq, text):
    stored = {"seq": seq, "role": "user", "content": text, "step_note": True}
    return stored, {"role": "user", "content": text}


def test_latest_of_a_kind_stays_and_recap_shares_with_recitation():
    window = [_note(1.1, "[Recitation — step 8] a"), _note(2.1, "[Recap — keep in mind] b"), _note(3.1, "[Recitation — step 16] c"),
              _note(4.1, "[Automatic tests after your edits] d"), _note(5.1, "[Automatic tests after your edits] e"),
              _note(6.1, "## The failing test, run before you started")]
    assert expired_step_notes(window) == {1.1, 2.1, 4.1}


def test_expired_notes_are_not_rendered():
    window = [_note(1.1, "[Recitation — step 8] a"), _note(2.1, "[Recitation — step 16] b")]
    state = WindowState(expired_notes={1.1})
    assert [stored["seq"] for stored, _ in render_window(window, state)] == [2.1]
