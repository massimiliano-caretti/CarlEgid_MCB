def count_words(text: str) -> int:
    return len(text.split())


def unique_words(text: str) -> list[str]:
    seen: dict[str, None] = {}
    for word in text.lower().split():
        seen.setdefault(word, None)
    return list(seen)
