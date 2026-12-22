"""The API's rate limiter."""

from collections import deque


class Limiter:
    """At most `limit` requests in any span of `window` seconds: a request at t is allowed when fewer than `limit`
    allowed requests have times in (t - window, t]. A sliding log of the last `limit` allowed times (memory bounded
    by `limit`): the oldest of them decides."""

    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.allowed: deque[float] = deque(maxlen=limit)

    def allow(self, now: float) -> bool:
        """Whether a request arriving at `now` (seconds, never decreasing) may go through."""
        if len(self.allowed) < self.limit or self.allowed[0] <= now - self.window:
            self.allowed.append(now)
            return True
        return False
