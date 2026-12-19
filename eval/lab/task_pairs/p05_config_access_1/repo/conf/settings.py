"""The project's settings: get(key, default). Tests call override()."""
_values: dict = {}


def get(key: str, default=None):
    return _values.get(key, default)


def override(**values) -> None:
    _values.clear()
    _values.update(values)
