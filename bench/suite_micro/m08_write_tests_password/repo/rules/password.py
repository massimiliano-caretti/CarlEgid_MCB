MIN_LENGTH = 8
MAX_LENGTH = 64


def problems(password: str, user: str = "") -> list[str]:
    """What is wrong with a password (empty list = acceptable)."""
    found = []
    if len(password) < MIN_LENGTH:
        found.append("too short")
    if len(password) > MAX_LENGTH:
        found.append("too long")
    if not any(c.isdigit() for c in password):
        found.append("no digit")
    if not any(c.isupper() for c in password):
        found.append("no upper case")
    if " " in password:
        found.append("contains a space")
    if user and user.lower() in password.lower():
        found.append("contains the user name")
    return found


def strength(password: str) -> str:
    """'weak', 'medium' or 'strong' from the length and the kinds of characters used."""
    kinds = sum((any(c.islower() for c in password), any(c.isupper() for c in password),
                 any(c.isdigit() for c in password), any(not c.isalnum() for c in password)))
    if len(password) >= 12 and kinds == 4:
        return "strong"
    if len(password) >= MIN_LENGTH and kinds >= 3:
        return "medium"
    return "weak"
