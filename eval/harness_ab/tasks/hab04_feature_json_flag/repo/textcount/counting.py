from dataclasses import dataclass


@dataclass
class Counts:
    lines: int = 0
    words: int = 0
    chars: int = 0

    def __add__(self, other: "Counts") -> "Counts":
        return Counts(self.lines + other.lines, self.words + other.words, self.chars + other.chars)


def count_text(text: str) -> Counts:
    return Counts(text.count("\n"), len(text.split()), len(text))
