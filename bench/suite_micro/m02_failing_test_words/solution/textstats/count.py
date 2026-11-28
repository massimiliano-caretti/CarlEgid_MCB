import re

WORD = re.compile(r"[^\W\d_]+(?:['-][^\W\d_]+)*")


def word_count(text: str) -> int:
    """Number of words: runs of letters of any alphabet; a hyphen or an apostrophe between two letters does
    not split a word ("well-known" and "don't" are one word each)."""
    return len(WORD.findall(text))
