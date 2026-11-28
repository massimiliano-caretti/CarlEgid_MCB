"""
`carlegid login | logout`: the account the CLI speaks for (accounts are mandatory: every chat belongs to its user).

    carlegid login [--username NAME] [--engine URL]   the password asked without echo (getpass), the authenticator
                                                      code when the account has two-step sign-in; the session token
                                                      kept 0600 in ~/.config/carlegid/cli.json, never printed
    carlegid logout [--engine URL]                    the session closed on the engine and forgotten here

CARLEGID_TOKEN, when set, still wins over the saved token (login then only reports it).
"""

from __future__ import annotations

import argparse
import getpass
import os
from typing import Callable, TextIO

from carlegid_cli.client import EngineClient, EngineError, default_engine_url, load_cli_config, save_cli_config

COMMANDS = ("login", "logout")
EXIT_ERROR = 1


def add_parsers(commands) -> None:
    login = commands.add_parser("login", help="sign in to your CarlEgid account (the CLI then sees your chats)",
                                description="Sign in: the password is asked without echo, the authenticator code "
                                            "when the account uses two-step sign-in. The session token is kept "
                                            "0600 in ~/.config/carlegid/cli.json and never printed.")
    login.add_argument("--username", metavar="NAME", help="the account's username (asked when missing)")
    login.add_argument("--engine", metavar="URL", help="engine address (default: detected)")
    logout = commands.add_parser("logout", help="close the CLI's session and forget its token")
    logout.add_argument("--engine", metavar="URL", help="engine address (default: detected)")


def cmd_account(args: argparse.Namespace, stdout: TextIO, stderr: TextIO, *,
                ask: Callable[[str], str] = input, ask_secret: Callable[[str], str] = getpass.getpass,
                client_factory: Callable[[str, str | None], EngineClient] | None = None) -> int:
    make = client_factory or (lambda url, token: EngineClient(url, token=token))
    try:
        url = getattr(args, "engine", None) or default_engine_url()
    except EngineError as exc:
        stderr.write(f"error: {exc.detail}\n")
        return EXIT_ERROR
    config = load_cli_config()
    if args.command == "logout":
        token = config.pop("token", None)
        if token:
            try:
                make(url, token).post("/api/auth/logout")
            except EngineError:                       # an engine off: the token is forgotten here all the same
                pass
        save_cli_config(config)
        stdout.write("Signed out.\n" if token else "Not signed in.\n")
        return 0
    if os.environ.get("CARLEGID_TOKEN"):
        stderr.write("note: CARLEGID_TOKEN is set and wins over the saved session\n")
    username = (getattr(args, "username", None) or ask("Username: ")).strip()
    password = ask_secret("Password: ")
    if not username or not password:
        stderr.write("error: username and password are needed\n")
        return EXIT_ERROR
    client = make(url, None)
    try:
        answer = client.post("/api/auth/login", {"username": username, "password": password}) or {}
        if answer.get("totp_required"):
            code = ask_secret("Authenticator code: ").strip()
            answer = client.post("/api/auth/login", {"username": username, "password": password, "code": code}) or {}
    except EngineError as exc:
        stderr.write(f"error: {exc.detail}\n")
        return EXIT_ERROR
    token, user = answer.get("token"), answer.get("user") or {}
    if not token:
        stderr.write("error: the engine gave no session\n")
        return EXIT_ERROR
    save_cli_config({**config, "token": token})
    stdout.write(f"Signed in as {user.get('display_name') or user.get('username') or username}.\n")
    return 0


__all__ = ["COMMANDS", "add_parsers", "cmd_account"]
