from .send import send


def remind(user: str, task: str) -> str:
    return send(user, f"remember {task}", urgent=False)


def alarm(user: str, reason: str) -> str:
    return send(user, f"ALARM {reason}", urgent=True)
