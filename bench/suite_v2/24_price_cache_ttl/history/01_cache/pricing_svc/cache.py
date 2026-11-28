from __future__ import annotations

import time
from typing import Any, Callable


class TTLCache:
    """Values expire `ttl_seconds` after they were stored."""

    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")
        self.ttl_seconds = ttl_seconds
        self._clock = clock
        self._items: dict[Any, tuple[float, Any]] = {}

    def get(self, key: Any, default: Any = None) -> Any:
        item = self._items.get(key)
        if item is None:
            return default
        stored_at, value = item
        if self._clock() - stored_at >= self.ttl_seconds:
            del self._items[key]
            return default
        return value

    def set(self, key: Any, value: Any) -> None:
        self._items[key] = (self._clock(), value)

    def clear(self) -> None:
        self._items.clear()
