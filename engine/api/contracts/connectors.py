"""Response contracts of Settings > Connectors (engine/api/routes/integrations/connectors.py): never a secret."""

from __future__ import annotations

from typing import Any

from engine.api.contracts import Contract


class ConnectorRow(Contract):
    """One catalogue entry with the owner's settings (engine/integrations/connectors/panel.py row)."""

    name: str
    label: str
    group: str
    status: str                  # native | planned
    self_hosted: bool
    read_only: bool              # never writes (Stripe, Shopify): no writes switch
    oauth: bool                  # the sign-in button serves it
    enabled: bool
    url: str
    account: str
    writes: bool
    permission: str              # ask | auto (trusted reads); the writes always ask
    options: dict[str, Any]
    secret: str                  # env | file | none: where the secret comes from, never its value
    problem: str                 # why an enabled connector has no tool ("" = none)
    tool: str                    # the registered tool ("" = none)


class ArchivedMcp(Contract):
    id: str
    name: str
    replaced_by: str
    replaced_by_name: str


class Connectors(Contract):
    groups: list[str]
    connectors: list[ConnectorRow]
    archived_mcp: list[ArchivedMcp]


class ConnectorSignIn(Contract):
    authorization_url: str       # the provider's page the owner's browser opens
    redirect_uri: str            # CarlEgid's page the provider sends the browser back to (registered by the owner)


class ConnectorSignedIn(Contract):
    connector: ConnectorRow


class MailSignInStatus(Contract):
    """The OAuth sign-in of the mail account (engine/security/auth/mail_oauth.py status): never a secret."""

    auth: str                    # password | oauth2
    state: str                   # password | signed_in | missing | expired | mismatch | invalid
    provider: str                # microsoft | google ("" for a password account)
    label: str
    tenant: str


class MailSignIn(Contract):
    authorization_url: str       # the provider's page the owner's browser opens
    redirect_uri: str            # CarlEgid's page the provider sends the browser back to (registered by the owner)
