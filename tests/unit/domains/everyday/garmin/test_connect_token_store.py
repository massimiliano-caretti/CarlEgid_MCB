"""Garmin Connect keeps its session with garminconnect >= 0.3.0, which has no garth any more (CN-8 review, 2026-10-29).

0.3.0 replaced garth with its own token client (Garmin().client, dump(path) -> garmin_tokens.json); a session that
looked only for `.garth` saved nothing, and every later login asked for the password and the MFA code again.
"""

from __future__ import annotations

from pathlib import Path

from engine.domains.everyday.garmin.connect import ConnectSession, token_dir


class NativeTokens:
    def __init__(self):
        self.dumped: list[str] = []

    def dump(self, path: str) -> None:
        self.dumped.append(path)
        Path(path, "garmin_tokens.json").write_text("{}")


class Garmin03:
    """The shape of garminconnect 0.3.x: a `client` with dump(), no `garth` attribute."""
    calls: list = []

    def __init__(self, email=None, password=None, return_on_mfa=False):
        self.email, self.password, self.client = email, password, NativeTokens()

    def login(self, tokenstore=None):
        Garmin03.calls.append(("login", tokenstore))
        return (None, None)

    def resume_login(self, state, code):
        Garmin03.calls.append(("resume", code))


class Module03:
    Garmin = Garmin03


def test_a_password_login_saves_the_native_tokens_and_the_next_login_uses_them(tmp_path, monkeypatch):
    monkeypatch.setenv("CARLEGID_GARMIN_EMAIL", "me@example.org")
    monkeypatch.setenv("CARLEGID_GARMIN_PASSWORD", "secret-pass")
    data = tmp_path / "data"
    first = ConnectSession(data, Module03)
    assert first.login() == "ok"
    tokens = token_dir(data)
    assert first.client.client.dumped == [str(tokens)]
    assert (tokens / "garmin_tokens.json").exists() and (tokens.stat().st_mode & 0o777) == 0o700
    Garmin03.calls.clear()
    assert ConnectSession(data, Module03).login() == "ok"
    assert Garmin03.calls == [("login", str(tokens))]                         # the saved tokens, no password
