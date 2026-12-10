"""
Native connectors (TODO CN-0 ... CN-7): CarlEgid's own clients of the owner's services, where no official MCP server
covers them or a direct REST client is lighter.

    spec.py          the catalogue's shapes (ConnectorSpec, Operation, Auth)
    catalog_*.py     the entries: documents (CN-1), work (CN-2), dev / infra (CN-3), databases (CN-4), science / ML
                     (CN-5), design / automation (CN-6), CRM / commerce (CN-7)
    catalog_cloud.py S3 / AWS / Azure / GCP read-only (CN-3), run by cloud.py and cloud_providers.py, signed by
                     sigv4.py and cloud_auth.py (no vendor SDK)
    catalog.py       all of them by name, and their rows for Settings
    config.py        one connector's settings and its credential (environment variable or data/secrets)
    rest.py          the HTTP calls (address guard, pinned public addresses, no redirects, size limit, OAuth refresh)
    webdav.py        WebDAV listings (Nextcloud)
    drivers.py       DuckDB, Redis, MySQL / MariaDB, MongoDB through their Python drivers (imported when called)
    remote.py        what SSH, SMB and MQTT share: the address and its guard, path checks, bounded content
    sftp.py          SSH / SFTP (asyncssh): files, allow-listed commands, host keys checked
    smb.py           NAS / SMB shares (smbprotocol's smbclient)
    mqtt.py          MQTT (paho-mqtt 2.x): a bounded subscribe, publish
    vault.py         an Obsidian vault on this computer
    tool.py          the tool of one connector (connector_<name>)
    hub.py           the enabled connectors: their tools, state and doctor rows (apply: one again after a change)
    saved.py         the settings chosen in Settings > Connectors (data/connectors.json, over settings.yaml)
    panel.py         what Settings > Connectors shows (never a secret)
    oauth.py         the sign-in button of the OAuth connectors (McpOAuthManager.start_direct, PKCE)
    doc_sync.py      OneDrive, SharePoint, Google Drive, Confluence synced into the document index (PC-4.5), through
                     doc_sync_providers.py (Graph delta, Drive listing and exports, Confluence pages)

Every connector is OFF until the owner configures it (integrations.connectors.services.<name>.enabled), read-only
unless the owner turns its writes on (never for Stripe and Shopify), and each write is confirmed in a dialog.
docs/CONNECTORS.md has the catalogue. CN-8 (the MCP catalogue's successors of the archived packages) is
engine/integrations/mcp_catalog.py, not this package.
"""
