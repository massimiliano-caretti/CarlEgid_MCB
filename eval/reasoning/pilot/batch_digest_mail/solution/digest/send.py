"""The weekly digest."""

from digest.gateway import MAX_RECIPIENTS


def send_digests(gateway, renderer, subscribers: list[dict]) -> int:
    """Every subscriber ({"email", "language"}, each e-mail address once) gets the weekly digest in their language:
    one render per language, then bulk calls of at most MAX_RECIPIENTS recipients. Returns the e-mails sent."""
    by_language: dict[str, list[str]] = {}
    for subscriber in subscribers:
        by_language.setdefault(subscriber["language"], []).append(subscriber["email"])
    sent = 0
    for language, emails in by_language.items():
        body = renderer.render("weekly", language)
        for start in range(0, len(emails), MAX_RECIPIENTS):
            chunk = emails[start:start + MAX_RECIPIENTS]
            gateway.send_bulk(chunk, body)
            sent += len(chunk)
    return sent
