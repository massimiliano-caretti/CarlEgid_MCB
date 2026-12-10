"""Response contracts of the company sign-in settings (engine/api/routes/system/sso_settings.py, PC-4.2)."""

from __future__ import annotations

from engine.api.contracts import Contract, Number


class SsoOidc(Contract):
    """integrations.oidc as the page shows it; the client secret only as where it is."""

    enabled: bool
    label: str
    issuer: str
    client_id: str
    secret_env_var: str
    scopes: str
    create_accounts: bool
    allowed_domains: list[str]
    groups_claim: str
    group_map: dict[str, str]              # the provider's value -> a CarlEgid group
    group_map_all: bool
    ready: bool                            # on, with an issuer and a client id: the sign-in button shows
    secret: str | None                     # "env", "file" or None (a public PKCE client)


class SsoLdap(Contract):
    """integrations.ldap as the page shows it; the service account's password only as where it is."""

    enabled: bool
    url: str
    start_tls: bool
    ca_file: str
    bind_dn: str
    password_env_var: str
    base_dn: str
    user_filter: str
    create_accounts: bool
    timeout_s: Number
    group_base_dn: str
    group_filter: str
    group_map: dict[str, str]              # a group's DN (or its cn) -> a CarlEgid group
    group_map_all: bool
    ready: bool                            # on, with an address and a base DN
    secret: str | None                     # "env", "file" or None


class SsoSettings(Contract):
    oidc: SsoOidc
    ldap: SsoLdap
    groups: list[str]                      # CarlEgid's groups (the names a map can point to)
    scim_groups: list[str]                 # the groups SCIM keeps: a sign-in never changes their members


class SsoSaved(SsoSettings):
    changed: list[str]                     # the keys written (and "secret" when one was kept)


class SsoCheckStep(Contract):
    step: str                              # discovery, keys, secret, groups_claim | connect, bind, base, groups, search
    ok: bool
    detail: str                            # plain words, never a secret


class SsoCheck(Contract):
    ok: bool
    steps: list[SsoCheckStep]
