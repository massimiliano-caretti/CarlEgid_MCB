"""Where the app keeps its files: data_dir(). Tests point it elsewhere with set_root()."""
from pathlib import Path

_root = Path.home() / ".notes"


def set_root(path) -> None:
    global _root
    _root = Path(path)


def data_dir() -> Path:
    _root.mkdir(parents=True, exist_ok=True)
    return _root
