"""The API's rate limiter."""


class Limiter:
    """At most `limit` requests in any span of `window` seconds."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.window_start: float | None = None
        self.count = 0

    def allow(self, now: float) -> bool:
        """Whether a request arriving at `now` (seconds, never decreasing) may go through."""
        if self.window_start is None or now - self.window_start >= self.window:
            self.window_start, self.count = now, 0
        if self.count < self.limit:
            self.count += 1
            return True
        return False
