from notes.paths import data_dir


def write_note(name: str, text: str) -> None:
    (data_dir() / f"{name}.txt").write_text(text, encoding="utf-8")
