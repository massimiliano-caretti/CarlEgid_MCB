"""The weekly digest."""


def send_digests(gateway, renderer, subscribers: list[dict]) -> int:
    """Every subscriber ({"email", "language"}, each e-mail address once) gets the weekly digest in their language.
    Returns the number of e-mails sent."""
    sent = 0
    for subscriber in subscribers:
        body = renderer.render("weekly", subscriber["language"])
        gateway.send(subscriber["email"], body)
        sent += 1
    return sent
