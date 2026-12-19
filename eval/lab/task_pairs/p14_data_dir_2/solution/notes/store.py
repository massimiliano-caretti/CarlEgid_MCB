from notes.paths import data_dir


def write_note(name: str, text: str) -> None:
    (data_dir() / f"{name}.txt").write_text(text, encoding="utf-8")


def read_note(name: str) -> str:
    path = data_dir() / f"{name}.txt"
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def list_notes() -> list[str]:
    return sorted(path.stem for path in data_dir().glob("*.txt"))
