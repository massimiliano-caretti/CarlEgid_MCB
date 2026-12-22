"""The obvious state machine (a decoy, never shown to the agent): a token bucket, full / partly full / empty, refilled
at limit / window tokens a second. It smooths the rate but still lets more than `limit` through in some spans."""


class Limiter:
    def __init__(self, limit: int, window: float):
        self.limit, self.window = limit, window
        self.tokens, self.last = float(limit), None

    def allow(self, now: float) -> bool:
        if self.last is not None:
            self.tokens = min(self.limit, self.tokens + (now - self.last) * self.limit / self.window)
        self.last = now
        if self.tokens >= 1:
            self.tokens -= 1
            return True
        return False
