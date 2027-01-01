"""
Routes of the optional accounts: registration, sign-in, sign-out, profile.

Without signing in CarlEgid works as a guest. After signing in the browser sends
the token in "Authorization: Bearer <token>" and sees only its own chats and memories.

Roles: the first account created from this computer is "admin" (owner);
the accounts created from the network are "user", and so is every account made with
an invite code (UNS-22, engine/security/auth/invites.py), wherever it is used. The owner
manages the users from /api/auth/users and the codes from /api/invites.
"""

import asyncio
import json
import logging
import os
import time
from collections import defaultdict, deque
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel

from engine.agents.chat.runner import ChatRunner
from engine.api.contracts import typed
from engine.api.contracts.accounts import (
    Account, AccountListItem, AccountOf, Registered, SessionRevoked, SessionsRevoked, SignedInDevice, StepUpVerified,
    TotpSetup,
)
from engine.api.contracts.records import Deleted
from engine.api.contracts.system import Me, SignIn, SignedOut
from engine.api.dependencies import (
    get_access, get_chat_runner, get_current_user, get_services, recent_sign_in, require_owner, require_user,
    session_token,
)
from engine.security.auth.access_policy import ROLE_ADMIN, ROLE_USER, Access, client_host
from engine.security.auth.account_cleanup import delete_account_and_data
from engine.security.auth import totp
from engine.security.auth.invites import InviteStore
from engine.security.auth.user_store import AuthError, TotpRequired
from engine.core.i18n import msg
from engine.core.ids import is_valid_id

logger = logging.getLogger(__name__)
from engine.core.service_views import AccountData, ConversationStorage

# Protection against repeated attempts to guess the password (per network address and per user name)
MAX_FAILED_LOGINS = 8
FAILED_LOGIN_WINDOW_S = 600
FAILED_FILE = "failed_logins.json"                    # SEC-5: kept across restarts

router = APIRouter(prefix="/api/auth", tags=["accounts"])


class RegisterBody(BaseModel):
    username: str
    password: str
    display_name: str | None = None
    gender: str | None = None                   # masculine / feminine / neutral (the interface requires one)
    invite_code: str | None = None              # the owner's invite code (needed from the network with registration_invites)


class LoginBody(BaseModel):
    username: str
    password: str
    code: str | None = None            # authenticator code (accounts with two-step sign-in)


class CodeBody(BaseModel):
    code: str


class PasswordBody(BaseModel):
    password: str


class NewUserBody(BaseModel):
    username: str
    password: str
    display_name: str | None = None
    role: str = ROLE_USER


class UserUpdateBody(BaseModel):
    role: str | None = None
    new_password: str | None = None


class ProfileBody(BaseModel):
    display_name: str | None = None
    gender: str | None = None
    current_password: str | None = None
    new_password: str | None = None


def _new_session(services: ConversationStorage, request: Request, user: dict) -> str:
    return services.users.create_session(user["id"], request.headers.get("user-agent", ""), client_host(request) or "")


def _login_keys(address: str, username: str) -> tuple[str, str]:
    return f"address:{address}", f"user:{(username or '').strip().lower()}"


class FailedLogins(defaultdict):
    """The recent failed sign-ins by key (monotonic times in memory), also kept in <data>/auth/failed_logins.json
    with wall-clock times (SEC-5): a restart does not reset the limit."""

    path: Path | None = None


def _failed_logins(request: Request) -> dict[str, deque]:
    """Recent failed sign-ins of this engine, by "address:..." and "user:..." key (read back from disk once)."""
    state = request.app.state
    if not hasattr(state, "failed_logins"):
        failed = FailedLogins(deque)
        services = getattr(state, "services", None)
        if services is not None:
            failed.path = Path(services.settings.paths.data_dir) / "auth" / FAILED_FILE
            try:
                saved = json.loads(failed.path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                saved = {}
            offset = time.monotonic() - time.time()          # wall clock -> this process's monotonic clock
            for key, moments in (saved.items() if isinstance(saved, dict) else ()):
                kept = [float(moment) + offset for moment in moments if isinstance(moment, (int, float))
                        and time.time() - float(moment) <= FAILED_LOGIN_WINDOW_S]
                if kept:
                    failed[str(key)].extend(sorted(kept)[-MAX_FAILED_LOGINS:])
        state.failed_logins = failed
    return state.failed_logins


def _save_failed(failed: dict[str, deque]) -> None:
    path = getattr(failed, "path", None)
    if path is None:
        return
    offset = time.time() - time.monotonic()
    data = {key: [round(moment + offset, 3) for moment in attempts] for key, attempts in failed.items() if attempts}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data))
        os.replace(temporary, path)
    except OSError:                                    # the limit still holds in memory
        pass


def _check_login_attempts(failed: dict[str, deque], *keys: str) -> None:
    for key in keys:
        attempts = failed[key]
        while attempts and time.monotonic() - attempts[0] > FAILED_LOGIN_WINDOW_S:
            attempts.popleft()
        if not attempts:
            failed.pop(key, None)
        elif len(attempts) >= MAX_FAILED_LOGINS:
            raise HTTPException(status_code=429, detail=msg("Too many failed attempts: try again in a few minutes"))


def _record_failed_login(failed: dict[str, deque], *keys: str) -> None:
    """Records a failure for the keys and drops the keys whose attempts are all older than the window (bounded memory)."""
    now = time.monotonic()
    for key in [key for key, attempts in failed.items() if not attempts or now - attempts[-1] > FAILED_LOGIN_WINDOW_S]:
        failed.pop(key, None)
    for key in keys:
        failed[key].append(now)
        while len(failed[key]) > MAX_FAILED_LOGINS * 2:      # bounded: only the count within the window matters
            failed[key].popleft()
    _save_failed(failed)


@router.post("/register", **typed(Registered))
async def register(body: RegisterBody, request: Request, access: Access = Depends(get_access),
                   services: ConversationStorage = Depends(get_services)):
    if not access.local and not services.settings.server.remote_registration:
        raise HTTPException(status_code=403, detail=msg("Creating accounts from the network is disabled: ask the owner"))
    invite = _invite_for_registration(request, access, services, body.invite_code)
    # The first account created at this computer becomes the owner (admin); an invited account never does
    role = ROLE_ADMIN if invite is None and access.local and services.users.admin_count() == 0 else ROLE_USER
    try:
        user = await asyncio.to_thread(services.users.register, body.username, body.password, body.display_name,
                                       role=role, gender=body.gender)
    except AuthError as exc:
        if invite is not None:
            InviteStore(services.database).release(invite["id"])     # the use is given back: no account was made
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    if invite is not None:
        _invite_used(services, invite, user, client_host(request))
    return {"user": user, "token": _new_session(services, request, user)}


def _invite_for_registration(request: Request, access: Access, services: ConversationStorage,
                             code: str | None) -> dict | None:
    """The invite this registration uses, one use reserved (None: no code given and none needed). A missing code from
    the network with server.registration_invites, or a code that does not work, is refused; wrong codes are rate
    limited per address like sign-ins."""
    if not (code or "").strip():
        if not access.local and getattr(services.settings.server, "registration_invites", False):
            raise HTTPException(status_code=403, detail=msg("An invite code from the owner is needed to create an account"))
        return None
    failed = _failed_logins(request)
    key = f"invite:{client_host(request) or '?'}"
    _check_login_attempts(failed, key)
    invite = InviteStore(services.database).reserve(code)
    if invite is None:
        from engine.api.routes.system.invites import audit_invite

        _record_failed_login(failed, key)
        audit_invite(services, "invite:refused", {"address": client_host(request) or "?"}, "denied",
                     "an invite code that does not work", None)
        raise HTTPException(status_code=403, detail=msg("This invite code does not work: it is wrong, used up, expired or revoked"))
    return invite


def _invite_used(services: ConversationStorage, invite: dict, user: dict, address: str | None) -> None:
    from engine.api.routes.system.invites import audit_invite

    InviteStore(services.database).record_use(invite["id"], user["id"])
    audit_invite(services, "invite:redeem", {"invite": invite["id"], "hint": invite["hint"], "user": user["id"],
                                             "address": address or "?"}, "ok",
                 f"@{user['username']} joined with the invite {invite['hint']} ({invite['uses']}/{invite['max_uses']})",
                 invite.get("created_by"))


@router.post("/login", **typed(SignIn))
async def login(body: LoginBody, request: Request, services: ConversationStorage = Depends(get_services)):
    failed = _failed_logins(request)
    address_key, user_key = _login_keys(client_host(request) or "?", body.username)
    _check_login_attempts(failed, address_key, user_key)
    try:
        user = await asyncio.to_thread(services.users.authenticate, body.username, body.password, body.code)
    except TotpRequired:
        return {"totp_required": True}             # password accepted: the interface now asks for the code
    except AuthError as exc:
        user = await _directory_sign_in(services, body)       # FEAT-20: the company directory's password (LDAP)
        if user is None:
            _record_failed_login(failed, address_key, user_key)
            raise HTTPException(status_code=401, detail=exc.args[0]) from exc
        if user == "totp":
            return {"totp_required": True}
    # Only this account's counter is cleared: signing in to one's own account does not reset the attempts made
    # from the same address against the others
    failed.pop(user_key, None)
    return {"user": user, "token": _new_session(services, request, user)}


async def _directory_sign_in(services: ConversationStorage, body: "LoginBody"):
    """The account the LDAP directory vouches for, "totp" when its code is needed, None (the reason logged)."""
    from engine.security.auth import ldap_auth

    if not ldap_auth.enabled(services.settings):
        return None
    try:
        return await asyncio.to_thread(ldap_auth.sign_in, services, services.settings, body.username, body.password,
                                       body.code)
    except TotpRequired:
        return "totp"
    except (ldap_auth.LdapRefused, AuthError) as exc:
        logger.info("Directory sign-in refused for %r: %s", body.username[:64], exc)
        return None


@router.post("/logout", **typed(SignedOut))
async def logout(request: Request, services: ConversationStorage = Depends(get_services)):
    token = session_token(request)
    if token:
        services.users.delete_session(token)
    return {"ok": True}


@router.get("/me", **typed(Me))
async def me(user: dict | None = Depends(get_current_user)):
    """Current user or null (guest)."""
    return {"user": user}


@router.patch("/me", **typed(Me))
async def update_me(body: ProfileBody, request: Request, user: dict = Depends(require_user),
                    services: ConversationStorage = Depends(get_services)):
    if body.new_password:
        failed = _failed_logins(request)
        keys = _login_keys(client_host(request) or "?", user["username"])
        _check_login_attempts(failed, *keys)        # a stolen session must not be a way to guess the password
        try:
            await asyncio.to_thread(services.users.authenticate, user["username"], body.current_password or "")
        except TotpRequired:
            pass                                    # the password is right (the session already passed the second step)
        except AuthError as exc:
            _record_failed_login(failed, *keys)
            raise HTTPException(status_code=400, detail=msg("Wrong current password")) from exc
    try:
        updated = await asyncio.to_thread(services.users.update_profile, user["id"], body.display_name,
                                          body.new_password, body.gender)
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    if body.new_password:                           # a new password signs out the other devices
        services.users.revoke_other_sessions(user["id"], session_token(request) or "")
    return {"user": updated}


# --------------------------------------------------------------------------- #
# Two-step sign-in and signed-in devices
# --------------------------------------------------------------------------- #

@router.post("/totp/setup", **typed(TotpSetup))
async def totp_setup(user: dict = Depends(require_user), services: ConversationStorage = Depends(get_services)):
    """Starts the setup: returns the secret and its QR code; it becomes active after /totp/enable with a valid code."""
    import segno

    try:
        secret = services.users.begin_totp_setup(user["id"])
    except AuthError as exc:                        # already active: turning it off needs the password (/totp/disable)
        raise HTTPException(status_code=409, detail=exc.args[0]) from exc
    uri = totp.provisioning_uri(secret, user["username"])
    return {"secret": secret, "uri": uri, "qr_svg": segno.make(uri, error="m").svg_inline(scale=5, border=2)}


@router.post("/totp/enable", **typed(AccountOf))
async def totp_enable(body: CodeBody, user: dict = Depends(require_user), services: ConversationStorage = Depends(get_services)):
    if not services.users.confirm_totp(user["id"], body.code):
        raise HTTPException(status_code=400, detail=msg("Wrong code: check the time on your phone and try again"))
    return {"user": services.users.get(user["id"])}


@router.post("/totp/disable", **typed(AccountOf))
async def totp_disable(body: PasswordBody, request: Request, user: dict = Depends(require_user),
                       services: ConversationStorage = Depends(get_services)):
    failed = _failed_logins(request)
    keys = _login_keys(client_host(request) or "?", user["username"])
    _check_login_attempts(failed, *keys)
    try:
        await asyncio.to_thread(services.users.authenticate, user["username"], body.password, None)
    except TotpRequired:
        pass                                        # the password is right: that is all we ask to turn it off
    except AuthError as exc:
        _record_failed_login(failed, *keys)
        raise HTTPException(status_code=400, detail=msg("Wrong password")) from exc
    from engine.security.auth.password_policy import single_factor_problem

    # SR26-02: an account never ends up single-factor with a password shorter than the single-factor minimum
    refused = single_factor_problem(body.password) if user.get("totp_enabled") else None
    if refused:
        raise HTTPException(status_code=409, detail=refused)
    services.users.disable_totp(user["id"])
    return {"user": services.users.get(user["id"])}


@router.post("/verify", **typed(StepUpVerified))
async def verify_again(body: PasswordBody, request: Request, user: dict = Depends(require_user),
                       services: ConversationStorage = Depends(get_services)):
    """SR26-06: the password entered again in this session (rate limited as a sign-in): sensitive administration is
    allowed for the next 10 minutes. An account of the company directory (LDAP) is checked there."""
    failed = _failed_logins(request)
    keys = _login_keys(client_host(request) or "?", user["username"])
    _check_login_attempts(failed, *keys)
    try:
        await asyncio.to_thread(services.users.authenticate, user["username"], body.password, None)
    except TotpRequired:
        pass                                        # the password is right: the session already passed the second step
    except AuthError as exc:
        vouched = await _directory_sign_in(services, LoginBody(username=user["username"], password=body.password))
        if not isinstance(vouched, dict) or vouched.get("id") != user["id"]:
            _record_failed_login(failed, *keys)
            raise HTTPException(status_code=400, detail=msg("Wrong password")) from exc
    until = services.users.mark_verified(session_token(request) or "")
    if until is None:
        raise HTTPException(status_code=401, detail=msg("Sign-in required"))
    failed.pop(keys[1], None)
    return {"verified": True, "valid_until": until}


@router.get("/sessions", **typed(list[SignedInDevice]))
async def list_sessions(request: Request, user: dict = Depends(require_user), services: ConversationStorage = Depends(get_services)):
    return services.users.list_sessions(user["id"], session_token(request))


@router.delete("/sessions/{session_id}", **typed(SessionRevoked))
async def revoke_session(session_id: str, user: dict = Depends(require_user), services: ConversationStorage = Depends(get_services)):
    return {"revoked": services.users.revoke_session(user["id"], session_id)}


@router.post("/sessions/revoke-others", **typed(SessionsRevoked))
async def revoke_other_sessions(request: Request, user: dict = Depends(require_user), services: ConversationStorage = Depends(get_services)):
    return {"revoked": services.users.revoke_other_sessions(user["id"], session_token(request) or "")}


# --------------------------------------------------------------------------- #
# User management (owner)
# --------------------------------------------------------------------------- #

@router.get("/users", **typed(list[AccountListItem]))
async def list_users(_: Access = Depends(require_owner), services: ConversationStorage = Depends(get_services)):
    return services.users.list_users()


@router.post("/users", dependencies=[Depends(recent_sign_in)], **typed(Account))
async def create_user(body: NewUserBody, access: Access = Depends(require_owner),
                      services: ConversationStorage = Depends(get_services)):
    """The owner creates an account (useful when registration from the network is disabled)."""
    from engine.security.auth.admin_people import audit

    try:
        user = await asyncio.to_thread(services.users.register, body.username, body.password, body.display_name,
                                       role=body.role)
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    audit(services, access.user_id, "account_create", {"user": user["id"], "role": user["role"]},
          f"{user['username']} ({user['role']})")                     # PC-4.4: the admin's actions
    return user


def _existing_user(services: ConversationStorage, user_id: str) -> dict:
    user = services.users.get(user_id) if is_valid_id(user_id) else None
    if not user:
        raise HTTPException(status_code=404, detail=msg("User not found"))
    return user


@router.patch("/users/{user_id}", dependencies=[Depends(recent_sign_in)], **typed(Account))
async def update_user(user_id: str, body: UserUpdateBody, access: Access = Depends(require_owner),
                      services: ConversationStorage = Depends(get_services)):
    user = _existing_user(services, user_id)
    try:
        if body.new_password:                       # SR26-02: a refused password changes nothing, the role neither
            services.users.check_new_password(user_id, body.new_password)
        if body.role and body.role != user["role"]:
            if user["id"] == access.user_id and not access.local:
                raise AuthError(msg("You cannot remove your own administrator role from the network"))
            if user["role"] == ROLE_ADMIN and services.users.admin_count() <= 1:     # PC-4.4: one stays
                raise AuthError(msg("At least one administrator must remain"))
            before = user["role"]
            user = services.users.set_role(user_id, body.role)
            from engine.security.auth.admin_people import audit
            audit(services, access.user_id, "role", {"user": user_id, "from": before, "to": body.role},
                  f"{user['username']}: {before} -> {body.role}")
        if body.new_password:
            await asyncio.to_thread(services.users.reset_password, user_id, body.new_password)
    except AuthError as exc:
        raise HTTPException(status_code=400, detail=exc.args[0]) from exc
    return user


@router.delete("/users/{user_id}", dependencies=[Depends(recent_sign_in)], **typed(Deleted))
async def delete_user(user_id: str, access: Access = Depends(require_owner), services: AccountData = Depends(get_services),
                      runner: ChatRunner = Depends(get_chat_runner)):
    user = _existing_user(services, user_id)
    if user["id"] == access.user_id:
        raise HTTPException(status_code=400, detail=msg("You cannot delete your own account from here"))
    if user["role"] == ROLE_ADMIN and services.users.admin_count() <= 1:            # PC-4.4: one always stays
        raise HTTPException(status_code=400, detail=msg("At least one administrator must remain"))
    await delete_account_and_data(services, runner, user_id)
    from engine.security.auth.admin_people import audit
    audit(services, access.user_id, "account_delete", {"user": user_id}, user["username"])   # PC-4.4
    return {"deleted": True}
