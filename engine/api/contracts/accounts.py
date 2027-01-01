"""
Response contracts of the accounts (engine/api/routes/system/auth.py) beyond sign-in: registration, the two-step
sign-in, the signed-in devices and the owner's user management (sign-in itself: system.SignIn / Me / SignedOut).
"""

from __future__ import annotations

from engine.api.contracts import Contract


class Account(Contract):
    """An account (engine/security/auth/user_store.py _user_to_dict): never its password or its secret."""

    id: str
    username: str
    display_name: str
    role: str                    # admin | user
    totp_enabled: bool
    created_at: str
    gender: str


class AccountListItem(Account):
    last_seen: str | None        # the most recent use of any of its sessions


class Registered(Contract):
    user: Account
    token: str


class AccountOf(Contract):
    """The signed-in account after a change of its two-step sign-in."""

    user: Account


class TotpSetup(Contract):
    secret: str
    uri: str                     # otpauth:// address, also drawn as qr_svg
    qr_svg: str


class SignedInDevice(Contract):
    """A session of the account (user_store.list_sessions): the id is a prefix of the token's hash."""

    id: str
    created_at: str
    last_seen: str
    user_agent: str
    address: str
    current: bool


class StepUpVerified(Contract):
    """SR26-06: the password was entered again; sensitive administration is allowed until valid_until (ISO, UTC)."""

    verified: bool
    valid_until: str


class SessionRevoked(Contract):
    revoked: bool


class SessionsRevoked(Contract):
    revoked: int                 # how many other devices were signed out


class OidcStart(Contract):
    """FEAT-20: where the browser signs in at the identity provider, and the address it comes back to."""

    authorization_url: str
    redirect_uri: str


class ScimState(Contract):
    """FEAT-20: SCIM provisioning on / off and where its token is ("env", "file" or None), never the token."""

    enabled: bool
    token: str | None
    env_var: str


class ScimToken(Contract):
    """A new SCIM token, shown once."""

    token: str
    enabled: bool


class LocalCode(Contract):
    """SEC-16b: a one-time code for the launcher's browser (null when the local owner proof is not asked)."""

    required: bool
    code: str | None = None
    expires_in: int | None = None


class LocalSession(Contract):
    """SEC-16b: the browser's local session, traded for a one-time code (sent as X-CarlEgid-Local-Proof)."""

    token: str
    expires_in: int


class LocalKeyRotated(Contract):
    """SEC-16b: a new local owner key was written; every local session and code ended."""

    rotated: bool
