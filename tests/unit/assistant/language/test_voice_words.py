"""engine/assistant/language/voice_words.py: the word markers of an answer, the options it used, what a message says."""

from __future__ import annotations

from engine.assistant.language import voice_words


def test_the_markers_of_an_answer():
    found = voice_words.markers("I think we should maybe try this, for example like a river. Haha! Is it ok? 😀")
    assert found["words"] == 16.0 and found["sentences"] == 3.0 and found["sentence_words"] == 5.33
    assert found["tentative"] > 0 and found["humour"] == 1.0 and found["analogy"] == 1.0
    assert (found["exclaim"], found["question"], found["emoji"]) == (1.0, 1.0, 1.0)
    empty = voice_words.markers("")
    assert empty["words"] == 0.0 and empty["sentence_words"] == 0.0 and empty["tentative"] == 0.0


def test_the_options_an_answer_used():
    short = {"words": 16.0, "sentences": 3.0, "sentence_words": 5.33, "humour": 1.0, "analogy": 1.0, "example": 1.0}
    assert voice_words.used(short, "what?") == {"rhythm": "short", "irony": "light", "examples": "analogy"}
    long = {"words": 130.0, "sentences": 6.0, "sentence_words": 21.7, "example": 2.0, "analogy": 1.0, "direct": 1.0,
            "gentle": 1.0, "story": 1.0}
    assert voice_words.used(long) == {"rhythm": "flowing", "concision": "ample", "irony": "none",
                                      "examples": "concrete", "disagreement": "gentle", "stories": "anecdote"}
    middle = {"words": 80.0, "sentences": 4.0, "sentence_words": 16.0, "direct": 2.0}
    assert voice_words.used(middle) == {"irony": "none", "disagreement": "direct", "stories": "summary"}
    lean = {"words": 30.0, "sentences": 1.0, "sentence_words": 30.0}
    assert voice_words.used(lean, "tell me about your day and what you think of it")["concision"] == "lean"


def test_expressions_count_only_when_the_message_did_not_say_them():
    assert ("en", "let's see") in voice_words.expressions_in("by the way, let's see", "hello")
    assert ("en", "let's see") not in voice_words.expressions_in("let's see", "ok, let's see then")


def test_what_a_message_says():
    assert [voice_words.language_of(text) for text in ("the cat is on the table", "il gatto è sul tavolo", "zzz")] \
        == ["en", "it", ""]
    assert [voice_words.task_of(text) for text in ("write a poem about cats", "dovrei cambiare lavoro?", "come stai?",
                                                   "what is the capital of France?", "explain how a car works",
                                                   "ok")] == ["creative", "advice", "chat", "factual", "explain",
                                                              "chat"]
    assert voice_words.mood_of({"upset": 0.9}) == "upset" and voice_words.mood_of({"happy": 0.5}) == "playful"
    assert voice_words.mood_of({"tired": 0.1}) == "neutral" and voice_words.mood_of({}) == "neutral"
    assert voice_words.profile_of("Could you please help! 😀") == {"words": 4, "emoji": True, "exclaim": True,
                                                                   "formal": True}


def test_the_features_of_a_message_keep_none_of_its_words():
    heard = voice_words.heard_features("come stai? sono stanco")
    assert heard == {"task": "chat", "mood": "tired", "lang": "it",
                     "profile": {"words": 4, "emoji": False, "exclaim": False, "formal": False}}
    assert "stanco" not in repr(heard)
