"""
"## Who you are talking to" of the stable prompt: a registered user by name; the owner at the computer itself (not
signed in, not from the network) as the owner, with their name from the long-term memory index; a network guest as a
guest.
"""

from __future__ import annotations

import re
from typing import Any


# The person's name in the long-term memory index ("- [user] user-name - Alex", "- [user] user-name-x - Il nome
# dell'utente è Alex."): the first entry named user-name* whose description is a name or says one
NAME_ENTRY = re.compile(r"^- \[(?:user|about the user)\] user-name[\w-]* - (.+)$", re.MULTILINE)
NAME_SAID = re.compile(r"^([A-ZÀ-Ý][a-zà-ÿ]{1,20})(?:\s+[A-ZÀ-Ý][a-zà-ÿ]{1,20})?\.?$|\b(?:name is|nome[^.]{0,30}?è|si chiama|"
                       r"mi chiamo|called|named)\s+([A-ZÀ-Ý][a-zà-ÿ]{1,20})\b")


def owner_name(memory_index: str) -> str:
    """The person's first name as the memory index holds it ("" when none is there)."""
    for description in NAME_ENTRY.findall(memory_index or ""):
        found = NAME_SAID.search(description.strip())
        if found:
            return found.group(1) or found.group(2)
    return ""


# the person's grammatical gender (their account's choice, users.gender), for every gendered language
GENDER_LINES = {
    "masculine": " They are a man: words about them are masculine (\"sei pronto\", \"sei stanco\"), and the two of you "
                 "together too (\"siamo pronti\", \"siamo uniti\", never \"pronte\", \"unite\").",
    "feminine": " They are a woman: words about them are feminine (\"sei pronta\", \"sei stanca\"), and the two of you "
                "together too when you are a woman as well (\"siamo pronte\").",
    "neutral": " They asked for neutral words: avoid gendered forms about them (\"ti senti a posto\" rather than \"sei "
               "pronto\" or \"sei pronta\").",
}
# an account with no gender recorded (users.gender ""): no guess (the owner, 2026-11-22: "Dormi tranquilla" said to a
# man), words that show none
UNKNOWN_GENDER = (" Their gender is not recorded: never guess it, speak to them in words that show none (\"dormi bene\","
                  " \"ti senti a posto\" rather than \"tranquillo\" or \"tranquilla\").")


# Live 2026-11-17: "Call them by name when it is natural" opened seven answers in a row with his name
# (engine/assistant/style/name_use.py adds the turn's own line)
SPARING = ("Use their name sparingly, as people do: in a greeting or now and then, never in every reply or to open "
           "each answer.")


def gender_line(ctx: Any) -> str:
    return GENDER_LINES.get(str(getattr(ctx, "user_gender", "") or ""), "")


def user_section(ctx: Any) -> str:
    if ctx.user_display_name:
        return (f"## Who you are talking to\nRegistered user: {ctx.user_display_name}. {SPARING}"
                f"{gender_line(ctx) or UNKNOWN_GENDER} The long-term memory and the instructions below are THEIRS "
                "(personal).")
    if not ctx.restricted:
        # live 2026-11-05 18:58: the owner at his own computer, not signed in, was presented as a "Guest user" and,
        # asked his own name, the answer said it had never been recorded, with his name in the memory
        name = owner_name(ctx.memory_index)
        named = f": {name}. {SPARING.rstrip('.')}" if name else \
            " (their name, when they told it, is in the long-term memory)"
        return (f"## Who you are talking to\nThe owner of this computer, at the computer itself (no account is needed "
                f"here){named}.{gender_line(ctx)} The long-term memory and the instructions below are THEIRS (personal).")
    return ("## Who you are talking to\nGuest user (not signed in). If they introduce themselves, you can remember their name "
            "with remember (type user).")


def working_rules(memory_index: str) -> str:
    """The rule lines ([feedback]) of the long-term memory index, for the turns that leave personal facts out."""
    return "\n".join(line for line in memory_index.splitlines() if line.startswith("- [feedback] "))


__all__ = ["GENDER_LINES", "SPARING", "UNKNOWN_GENDER", "gender_line", "owner_name", "user_section", "working_rules"]

