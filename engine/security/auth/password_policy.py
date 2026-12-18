"""
The one password policy (SR26-02): registration, a change of one's own password and an administrator's reset all
pass through check() (user_store.py), and nothing else sets a password.

NIST SP 800-63B-4 (section 3.1.1.2), with nothing sent anywhere:
  - the password is normalised with NFKC (password_hashing.normalize, the same form that is hashed) and counted in
    characters (code points) after it;
  - at least MIN_SINGLE_FACTOR (15) characters when the password is the only factor, MIN_WITH_SECOND_FACTOR (8) when
    the account has two-step sign-in (TOTP) active; at most MAX_LENGTH (256): long passphrases, spaces and any
    script are welcome, there is no composition rule;
  - refused: a password of the built-in list of common ones (COMMON, written here, never downloaded; also with
    digits or symbols around it, or repeated), one character repeated, a run of a keyboard row or of the digits, and
    the user's own name (user name or display name, also with only digits or symbols added).

The policy is checked only when a password is SET: an existing password keeps signing in whatever its length
(authentication never calls this). Removing two-step sign-in from an account whose password is shorter than
MIN_SINGLE_FACTOR is refused (routes/system/auth.py totp_disable): the user changes the password first, then turns
the second step off, so no account ends up single-factor with an 8-character password.
"""

from __future__ import annotations

import re

from engine.core.i18n import msg
from engine.security.auth.password_hashing import normalize

MIN_SINGLE_FACTOR = 15
MIN_WITH_SECOND_FACTOR = 8
MAX_LENGTH = 256
MIN_NAME_CHARS = 3                    # a shorter name is not looked for inside the password

# The most used passwords and the words they are built on (lower case, letters and digits only: compared with the
# password reduced the same way). Short ones matter with two-step sign-in (8 characters), long ones without it.
COMMON = frozenset("""
123456 1234567 12345678 123456789 1234567890 12345678910 123123 123321 111111 1111111 11111111 000000 00000000
654321 666666 777777 888888 987654321 121212 112233 159753 147258369 123qwe qwe123 1q2w3e 1q2w3e4r 1q2w3e4r5t
1qaz2wsx qazwsx qwerty qwertyui qwertyuiop qwerty123 asdfgh asdfghjk asdfghjkl zxcvbn zxcvbnm azerty qwertz
password password1 password12 password123 passw0rd p4ssw0rd pass pass123 passpass passwort motdepasse contrasena
contraseña senha parola parolachiave passwordpassword mypassword newpassword changeme changeit letmein welcome
welcome1 welcomeback login admin admin123 administrator root toor user guest test test123 testing default secret
secret123 master masterkey access iloveyou iloveyou2 loveyou lovely love sunshine princess dragon monkey shadow
superman batman football baseball soccer hockey basketball starwars pokemon minecraft whatever trustno1 freedom
hello hello123 helloworld abc123 abcd1234 abcdef abcdefgh alphabet internet computer michael jordan23 jessica
ashley daniel charlie thomas killer hunter hunter2 ninja mustang jennifer michelle andrew joshua matthew pepper
cheese summer winter spring autumn flower forever family friends cookie chocolate banana orange purple samsung
google facebook linkedin microsoft apple android iphone dolphin tigger buster ginger maggie bailey jordan harley
ranger robert soccer1 zaq12wsx q1w2e3r4 q1w2e3r4t5 a1b2c3 a1b2c3d4 aa123456 qweasd qweasdzxc 7777777 55555555
ciao ciao123 amore tesoro juventus napoli inter milan roma lazio forzainter forzamilan forzanapoli forzajuve
calcio pallone ilovepizza pizza mamma papa famiglia benvenuto benvenuti cambiami accesso segreto segreta
carlegid correcthorsebatterystaple thequickbrownfoxjumpsoverthelazydog letmeinletmein qwertyqwerty
iloveyouiloveyou 1234512345 1234567812345678 abcabcabc
""".split())

KEYBOARD_ROWS = ("1234567890" * 3, "0987654321" * 3, "qwertyuiopasdfghjklzxcvbnm", "azertyuiopqsdfghjklmwxcvbn",
                 "qwertzuiopasdfghjklyxcvbnm", "abcdefghijklmnopqrstuvwxyz" * 2)
_NOT_ALNUM = re.compile(r"[\W_]+", re.UNICODE)
_DIGITS_AROUND = re.compile(r"^\d*(.*?)\d*$")


def _compact(text: str) -> str:
    """Lower case, letters and digits only ("P@ss-Word 1!" -> "pssword1"); a text of symbols only (emoji, punctuation)
    keeps its symbols, spaces left out."""
    folded = normalize(text).casefold()
    return _NOT_ALNUM.sub("", folded) or "".join(folded.split())


def _repeated(text: str) -> bool:
    """One short piece repeated ("abcabcabc", "aaaaaaaaaa"), or a stretch of one keyboard row or of the digits."""
    if len(text) < 2:
        return True
    for size in range(1, len(text) // 2 + 1):
        if len(text) % size == 0 and text[:size] * (len(text) // size) == text:
            return True
    return any(text in row or text[::-1] in row for row in KEYBOARD_ROWS)


def _common(compact: str) -> bool:
    core = _DIGITS_AROUND.match(compact).group(1)            # "2024password!!" -> "password"
    if compact in COMMON or core in COMMON or _repeated(compact):
        return True
    return any(len(piece) >= 4 and piece * (len(compact) // len(piece)) == compact for piece in COMMON)


def _is_name(compact: str, names: tuple[str, ...]) -> bool:
    """The password is the user's name, repeated or with only digits / symbols added ("Alice1990!", "alicealice")."""
    for name in names:
        if len(name) >= MIN_NAME_CHARS and name in compact and not re.sub(r"\d", "", compact.replace(name, "")):
            return True
    return False


def minimum(second_factor: bool) -> int:
    return MIN_WITH_SECOND_FACTOR if second_factor else MIN_SINGLE_FACTOR


def problem(password: str | None, *, username: str = "", display_name: str = "",
            second_factor: bool = False) -> str | None:
    """Why this new password is refused (a msg() text for the user), None when it may be set."""
    text = normalize(password or "")
    needed = minimum(second_factor)
    if len(text) < needed or not text.strip():
        return msg("The password must have at least {count} characters", count=needed)
    if len(text) > MAX_LENGTH:
        return msg("The password can have at most {count} characters", count=MAX_LENGTH)
    compact = _compact(text)
    if _is_name(compact, (_compact(username), _compact(display_name))):
        return msg("The password must not be your name")
    if _common(compact):
        return msg("This password is too common or too easy to guess: choose another one")
    return None


def single_factor_problem(password: str | None) -> str | None:
    """Why an account whose password this is may not lose its second factor (shorter than the single-factor minimum)."""
    if len(normalize(password or "")) >= MIN_SINGLE_FACTOR:
        return None
    return msg("Your password is shorter than {count} characters: change it first, then turn off two-step sign-in",
               count=MIN_SINGLE_FACTOR)


__all__ = ["COMMON", "MAX_LENGTH", "MIN_SINGLE_FACTOR", "MIN_WITH_SECOND_FACTOR", "minimum", "problem",
           "single_factor_problem"]
