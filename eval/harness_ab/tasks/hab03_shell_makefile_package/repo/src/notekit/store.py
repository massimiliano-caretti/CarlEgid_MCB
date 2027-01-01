from pathlib import Path


def add_note(folder: Path, title: str, text: str) -> Path:
    path = Path(folder) / f"{title.strip().replace(' ', '_')}.txt"
    path.write_text(text, encoding="utf-8")
    return path
