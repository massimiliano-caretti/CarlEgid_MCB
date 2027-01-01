"""The mail gateway client (in memory here: it keeps what it was asked to send and counts the calls)."""

MAX_RECIPIENTS = 50


class Gateway:
    def __init__(self):
        self.calls = 0
        self.outbox: list[tuple[str, str]] = []           # (recipient, body) of every e-mail sent

    def send(self, recipient: str, body: str) -> None:
        self.calls += 1
        self.outbox.append((recipient, body))

    def send_bulk(self, recipients: list[str], body: str) -> None:
        """The same body to up to MAX_RECIPIENTS recipients in one call."""
        if not recipients or len(recipients) > MAX_RECIPIENTS:
            raise ValueError(f"1 to {MAX_RECIPIENTS} recipients per call, got {len(recipients)}")
        self.calls += 1
        self.outbox.extend((recipient, body) for recipient in recipients)
