OUTBOX: list[str] = []


def send(user: str, message: str, *, urgent: bool = False) -> str:
    """Queues a message; urgent ones are marked with a leading '!'."""
    line = f"{'!' if urgent else ''}{user}: {message}"
    OUTBOX.append(line)
    return line
