# Native connectors

CarlEgid's own clients of the owner's services (TODO.md "Connector catalogue", CN-0 ... CN-7; CN-8, the MCP
catalogue's successors of the archived reference packages, lives in `engine/integrations/mcp_catalog.py`). Code:
`engine/integrations/connectors/` (its `__init__.py` maps the modules); tests:
`tests/unit/integrations/connectors/` (offline: `httpx.MockTransport`, fake driver modules, DuckDB in memory,
an asyncssh server on 127.0.0.1 with generated keys, a fake smbclient and a fake MQTT client; no account).

## Rules

- **Off until configured.** No connector has a tool, a connection, a name lookup or a process until the owner sets
  `integrations.connectors.services.<name>.enabled: true`. With none configured nothing of the package is imported
  and the tool schemas are byte-identical to before (the schema-token ratchet sees no change). A connector turned on
  without what its address needs (`url` of a self-hosted one, an option such as Zotero's `library_id` or Shopify's
  `shop`, the `account` of an HTTP basic sign-in) gets no tool, and the doctor says why.
- **One tool per connector turned on**: `connector_<name>`, owner only, its operations in a compact catalogue
  (`find_tools 'connector_<name> <operation>'` shows one operation's arguments). Cost when on: about 180-480
  schema tokens per connector (Google Workspace, the largest, about 480). An entry with `keywords` (every CN-5 ...
  CN-7 one) is keyword-only: its tool is offered when the request names the service, never as a semantic extra.
- **Read-only by default.** The operations that change something (a draft e-mail, never a sent one; a task, card,
  row, note, event; starting or stopping a container / VM; scaling a deployment; a build; an MLflow tag, a Figma
  comment, an n8n workflow switched on or off, a Node-RED inject; a HubSpot / Salesforce / Odoo record) exist only
  with `writes: true`, and every call of one shows its dialog every time (full access and "always allow" never
  approve it). A tool offering no write is read-only. Reads follow `permission` (ask by default; `auto` = the
  connector's "trusted reads", set by the owner in Settings > Connectors: its reads run without a dialog while
  every write still asks at every call; the owner's own `agent.permissions` entry for the tool wins).
- **Never, whatever the settings say**: Stripe and Shopify write nothing (`read_only` entries: `writes: true` is
  ignored and the doctor says so; Shopify sends only the catalogue's fixed GraphQL queries, the model fills their
  variables); Odoo deletes nothing (no `unlink` operation).
- **Path values** are plain identifiers (letters, digits, `- _ . ~ : @ = + ,`; never `.` or `..`), so an argument
  can never change the endpoint. Declared exceptions: `raw_path` (a file path, never `..`), `slash_path`
  (`owner/name`), and the free-text values of `spec.FREE_TEXT_PATH` (a sheet range, an index pattern, an Outlook
  id), each quoted as one segment. The owner's options that fill a base address (a shop, a library id, an API
  version) must be plain names: a shop never brings its own host.
- **Secrets** only in `CARLEGID_CONNECTOR_<NAME>` or `data/secrets/connector_<name>` (mode 600), never in
  settings.yaml, a tool argument, the model's text or the logs (errors are scrubbed). OAuth services take a refresh
  record `{"client_id", "client_secret", "refresh_token"}` of the owner's own OAuth client; access tokens live in
  memory only and are refreshed shortly before they expire and once after a 401.
- **Addresses.** Cloud APIs: https only, only the hosts of the catalogue entry, pinned public addresses (DNS
  rebinding safe), no redirects (a 3xx answer is an error). Self-hosted services: the address the owner typed
  (private addresses allowed), each request through the SSRF guard (no link-local / metadata address, never
  CarlEgid's own ports, no `user:pass@`), on that origin only. Answers are read up to 2 MB and fenced as untrusted
  data (group `connectors` in the injection guard).
- **Libraries** (DuckDB, Redis, PyMySQL, pymongo, asyncssh, smbprotocol, paho-mqtt) are in CarlEgid's environment
  since 2026-10-29 (the owner's approval) and each is imported only when its connector is called; CarlEgid never
  installs one itself, and in an environment without it the call and the doctor give its install command and
  size. SQL must be ONE read statement and runs read-only; Redis takes an allow-list
  of read commands; MongoDB refuses `$out` / `$merge`.
- **SSH / SFTP** (`sftp.py`): the host key is always checked against `options.known_hosts` (default
  `~/.ssh/known_hosts`; a missing file refuses every host). An unknown or changed host is refused, and the answer
  gives its SHA256 fingerprint and the `known_hosts` line to add once the owner has compared it with the server's
  own. `~/.ssh/config` and the default keys are never used: the secret is the password or an unencrypted private
  key dedicated to CarlEgid. A key with a passphrase goes through the owner's ssh-agent only: `ssh-add` it in the
  session CarlEgid starts from and set `options.agent: true` (`options.agent_key: SHA256:...` limits the login to
  that key, as `ssh-add -l` prints it); CarlEgid never sees the key nor its passphrase, and the agent is never
  forwarded to the server. Reads: `list`, `stat`, `read` (2 MB at most, base64 when binary).
  `run` runs only a name of `options.commands` (exact match, default none), each argument quoted for the remote
  shell (no `;`, `|`, `$()` interpolation), stdout / stderr read up to 200 kB each. Writes: `upload` (never replaces
  unless `overwrite`), `mkdir`, `remove` (one file or one empty folder).
- **NAS / SMB** (`smb.py`): paths stay inside `options.share` (no `..` segment, no `:` streams, no wildcard);
  `list`, `stat`, `read` (2 MB at most); writes `upload`, `mkdir`, `remove` as for SSH. One session per call in a
  private connection cache, closed after it.
- **MQTT** (`mqtt.py`, paho-mqtt 2.x with `CallbackAPIVersion.VERSION2`): `subscribe` listens to topic filters (`+`
  and `#` as MQTT defines them) for at most 60 s and 500 messages, then disconnects; each payload is cut at 4 kB by
  default (64 kB at most), text when UTF-8, else base64. `publish` (no wildcard, retain off unless asked) is the one
  write. TLS with `mqtts://` or `options.tls: true` (`ca_file` for the broker's CA); the password is the secret,
  optional for an anonymous broker. A fresh client per call (random id, no reconnection).
- **Diagnostics**: one doctor row per connector turned on (group "connectors": missing credential, option or
  library, TLS verification off, writes asked of a read-only connector, no address, an unknown or planned name)
  and an info row naming the ones that go online (cloud APIs, and self-hosted ones at an address outside this
  computer and the home network).

## Configuration

```yaml
integrations:
  connectors:
    services:
      todoist: {enabled: true}                       # secret: CARLEGID_CONNECTOR_TODOIST
      nextcloud: {enabled: true, url: https://cloud.example.org, account: max}
      google: {enabled: true, writes: false}         # secret: the refresh record (JSON)
      microsoft365: {enabled: true, options: {tenant: common}}
      obsidian: {enabled: true, options: {vault: ~/Notes}}
      duckdb: {enabled: true, options: {database: ~/data/sales.duckdb}}
      docker: {enabled: true, url: unix:///var/run/docker.sock}
      proxmox: {enabled: true, url: https://pve.lan:8006, ca_file: ~/pve-ca.pem}
      huggingface: {enabled: true}                   # no secret needed for public repositories
      kaggle: {enabled: true, account: ada}          # secret: the API key
      zotero: {enabled: true, options: {library_id: "1234567"}}     # library_type: users (default) | groups
      n8n: {enabled: true, url: "http://127.0.0.1:5678", writes: true}
      odoo: {enabled: true, url: https://erp.example.com, options: {database: prod}}
      salesforce: {enabled: true, url: https://acme.my.salesforce.com}   # options.api_version: v62.0 by default
      shopify: {enabled: true, options: {shop: my-store}}             # options.api_version: 2026-07 by default
      ssh: {enabled: true, url: "ssh://server.lan:22", account: max,  # secret: password or private key
            options: {known_hosts: ~/.ssh/known_hosts, commands: [uptime, df, journalctl]}}
      smb: {enabled: true, url: smb://nas.lan, account: max, options: {share: documents}}
      mqtt: {enabled: true, url: "mqtts://broker.lan:8883", account: carlegid, ca_file: ~/broker-ca.pem}
```

## Cloud (CN-3: S3, AWS, Azure, Google Cloud)

Read-only always (`read_only` entries: no operation writes, `writes: true` is ignored and the doctor says so), a
small fixed list of operations each (never an arbitrary action or API call), signed HTTP written in CarlEgid with no
vendor SDK: `catalog_cloud.py` (entries, settings checks), `cloud.py` (the shared runner, S3), `cloud_providers.py`
(AWS, Azure, GCP), `cloud_auth.py` (the sign-ins), `sigv4.py` (AWS Signature Version 4, checked against the AWS test
vectors and the S3 reference examples in `tests/unit/integrations/connectors/test_sigv4.py`). The provider hosts are
reached over https only, through the pinned client; a custom S3 endpoint (MinIO, Garage, a NAS) follows the
self-hosted rules (SSRF guard, private addresses allowed). An object or blob read asks for a byte range cut to the
2 MB answer cap and returns text, or base64 of the first 6 000 bytes when the content is binary.

| Connector | Operations | Credential (`CARLEGID_CONNECTOR_<NAME>` or `data/secrets/connector_<name>`) | Options |
|---|---|---|---|
| `s3` | buckets (ListBuckets), objects (ListObjectsV2: prefix, delimiter, continuation), head (HeadObject), get (GetObject with a range) | `account` = access key id, secret = secret access key; or JSON `{"access_key_id", "secret_access_key", "session_token"}` | `provider` aws (default) / r2 / b2 / wasabi / custom; `region` (us-east-1 by default; R2 signs "auto"); `account_id` (R2); `endpoint` or `url` (custom); `style` virtual / path (virtual except custom; a bucket with "." goes path style); `unsigned_payload: true` |
| `aws` | identity (STS GetCallerIdentity), regions, instances (EC2 DescribeInstances), metrics (CloudWatch ListMetrics), metric_data (GetMetricData, one metric), costs (Cost Explorer GetCostAndUsage, billed USD 0.01 per call) | as `s3`, an IAM user with ReadOnlyAccess | `region` (required) |
| `azure` | subscriptions, resource_groups, resources, virtual_machines, vm_status (instanceView), metrics (Azure Monitor); containers, blobs, blob_properties, blob_read (Blob Storage) | JSON `{"tenant_id", "client_id", "client_secret"}` of an app registration with Reader (client-credentials token from login.microsoftonline.com); for Blob Storage also `storage_key` (Shared Key) or `sas`, else the token with Storage Blob Data Reader | `subscription_id`, `storage_account` |
| `gcp` | buckets, objects, object, object_read (Cloud Storage JSON API), instances (Compute Engine, all zones or one), metric_descriptors, time_series (Cloud Monitoring) | the service account's JSON key file (roles/viewer): a JWT signed RS256 with `cryptography` exchanged at oauth2.googleapis.com for a cloud-platform.read-only token | `project` (the key's project_id when unset) |

```yaml
      # under integrations.connectors.services
      s3: {enabled: true, account: AKIA..., options: {provider: aws, region: eu-west-1}}
      # a local MinIO instead: s3: {enabled: true, account: minio-key, url: "http://192.168.1.5:9000",
      #                            options: {provider: custom}}
      # several stores behind the one tool: named profiles (profiles.py), the model picks one with `profile`
      # s3: {enabled: true, options: {default_profile: aws, profiles: {
      #        aws: {provider: aws, region: eu-west-1, account: AKIA...},
      #        minio: {provider: custom, endpoint: "http://192.168.1.5:9000", account: minio-key,
      #                permission: auto}}}}
      aws: {enabled: true, account: AKIA..., options: {region: eu-west-1}}
      azure: {enabled: true, options: {subscription_id: 0000-..., storage_account: mydata}}
      gcp: {enabled: true, options: {project: my-project}}
```

Each S3 profile has its own secret (`CARLEGID_CONNECTOR_S3_<PROFILE>` or `data/secrets/connector_s3_<profile>`),
its own `account`, `url`, `permission`, `verify_tls`, `ca_file`, `timeout_s`; the other keys are options over the
connector's. Trusted reads stay per profile: the tool reads without a dialog only for a profile with
`permission: auto`, every call to another profile asks. Settings > Connectors shows the profiles (names, trust,
where each secret comes from) and edits the plain options; the profiles are settings.yaml's and a save from the
panel never drops them.

Google Cloud needs the Python library `cryptography` to sign its JWT; CarlEgid never installs it: without it the
connector gets no tool and the doctor row says "needs the Python library cryptography".

Keys of each entry: `enabled`, `url`, `account`, `secret_env_var`, `writes`, `permission`, `timeout_s`,
`verify_tls`, `ca_file`, `options` (checked by the doctor like every settings section).

## Settings > Connectors (the owner's panel)

The web interface lists every catalogue entry by area (`interface/js/components/connectors_settings.js`,
`connectors_dialog.js`; routes `engine/api/routes/integrations/connectors.py`, owner only: a network user never sees
or changes a connector). Each connector's dialog sets:

- **on / off, address, account, options**: saved in `data/connectors.json` (mode 600), applied at once (the tool
  is registered again, its cached access token dropped) and read over settings.yaml at the next start
  (`connectors/saved.py`). `secret_env_var`, `timeout_s` and `ca_file` stay settings.yaml's. A planned entry cannot
  be turned on; an address is `http(s)://` or `unix://`.
- **writes yes / no**: never offered for a `read_only` entry (Stripe, Shopify); the engine refuses it too.
- **reads**: ask (default) or trusted reads (`permission: auto`). Writes always ask, at every call.
- **the secret**: shown only as its source (saved / environment variable / none). The field sets or replaces it:
  the engine writes `data/secrets/connector_<name>` with mode 600 and never sends it back (answers, validation
  errors: `engine/api/errors.py` hides the value of a secret field). A set `CARLEGID_CONNECTOR_<NAME>` still wins.
- **sign-in** (Google, Microsoft 365, SharePoint, Dropbox, Box; Salesforce through a connected app): the owner creates the
  OAuth client at the provider, registers CarlEgid's interface address (`http://localhost:<interface port>/`, the
  panel shows it) as redirect URI and types the client id (and the client secret when the provider needs one).
  The flow is `McpOAuthManager.start_direct` (`engine/integrations/mcp_oauth.py`): authorization code with PKCE
  S256, a single-use `state` bound to the account that started it (10 minutes), the code posted back by the
  interface to `POST /api/connectors/oauth/complete`. The endpoints and scopes are the catalogue's
  (`Auth.oauth_authorize_url / oauth_scope / oauth_write_scope / oauth_params`): the read scopes only, the write
  scopes added only while the connector's writes are on; Google gets `access_type=offline&prompt=consent`, Dropbox
  `token_access_type=offline`, Microsoft `offline_access`, Salesforce `refresh_token`. What is stored is the refresh
  record the connectors already read (`{"client_id", "client_secret", "refresh_token"}`, mode 600); the access
  tokens are asked by the connector itself as before. An answer without a refresh token is refused, saying why.

Below the list: the archived entries of the MCP catalogue with the one to use instead (`replaced_by`).

## Imported from an OpenAPI specification (FEAT-5)

Settings > Native connectors > **Import from OpenAPI…** (`engine/integrations/connectors/openapi_import.py`,
`POST /api/connectors/openapi/preview`, `POST /api/connectors/openapi`, `DELETE /api/connectors/openapi/{name}`): the
address of an OpenAPI 3.0 / 3.1 or Swagger 2.0 spec (JSON or YAML), or its text pasted. The chosen operations (at
most 64) become the connector `api_<name>` (group "imported", off, its address saved), set like the catalogue's
(secret, writes asked one by one, trusted reads) and removable; the record is `data/openapi_connectors.json`
(mode 600). The spec's address follows the owner-typed rule of the SSRF guard: a private address is accepted, never
a link-local / metadata address or CarlEgid's own ports, and no redirect is followed.

Checked live on a staging copy on 2026-12-01 (`docs/research/2026-12-01-tools_formats-live-checks.md`): a real
FastAPI service on 127.0.0.1 with an API key in a header, imported by address (preview 15 ms), switched on with its
key, called through `carlegid mcp-serve` with the official MCP SDK client: reads answered with the saved key, a
write refused while writes are off (it is not even offered), asked at every call once writes are on (declined:
nothing reached the service; allowed once: one POST), trusted reads without a dialog; then removed with its secret.
CarlEgid's own `/openapi.json` (708 KB, 493 operations) is refused by address (the guard) and parsed in 48 ms when
pasted.

## Synced into the document index (PC-4.5)

Four document services can also be mirrored into the knowledge index and kept in sync: Documents > **Add cloud
documents** (`interface/js/components/documents_connectors.js`; `GET /api/knowledge/connectors`,
`GET /api/knowledge/connectors/{service}/locations`, `POST /api/knowledge/connector`, owner only).

| Service | Connector (its secret, its sign-in) | What is mirrored | How a sync finds the changes |
|---|---|---|---|
| OneDrive | `microsoft365` (Files.Read) | a folder path, or the whole drive | whole drive: Graph `/me/drive/root/delta`, the deltaLink kept as the cursor (an expired one, HTTP 410, lists the drive again); a folder: its children walked, compared with the mirror |
| SharePoint | `sharepoint` (Sites.Read.All Files.Read.All) | a document library of a site (picked from `/sites/{site}/drives`), optionally one folder | as OneDrive, on `/drives/{id}` |
| Google Drive | `google` (drive.readonly) | a folder and its sub-folders, or My Drive | the folder listed (`files.list`) and compared with the mirror by `version`; Docs / Sheets / Slides / Drawings exported to .docx / .xlsx / .pptx / .pdf, forms and other Google types skipped |
| Confluence | `confluence` (API token with `account` = the Atlassian e-mail on Cloud, or a Data Center personal access token with no account) | the current pages of a space | the pages listed (REST v1 `/rest/api/content`), compared by version number; each page written as an HTML document (title, author, date, the storage-format body) |

- **Nothing is contacted** unless the connector is on and usable (the same `enabled`, address and options as its
  tool); the dialog shows each service's state and sends the owner to Settings > Connectors when it is not ready.
  The credential, the address checks, the OAuth refresh and the 401 retry are the connector's own
  (`connectors/rest.py`: `fetch` for listings, `download` streaming a file); Graph's pre-authenticated download
  address (`*.sharepoint.com`, `*.1drv.com`...) is the only redirect followed, over https and without the
  credential. A user who blocked the Internet with the WEB button gets no sync of an online service, and a sync
  lights the WEB icon while it runs.
- **The mirror** (`engine/knowledge/connector_source.py`): `data/knowledge_connectors/<source id>/`, flat file names
  (the item's name cleaned of every separator plus a hash of its id: nothing is ever written outside the folder),
  a small state file (`.carlegid_sync.json`: the cursor, item id -> file and version). New and changed items are
  downloaded, the copies of the items that disappeared are deleted, and so is any file the state does not name.
  Limits (`knowledge:`): `connector_max_file_mb` (15: a larger file is not copied and the notice names it),
  `connector_max_sync_mb` (500: the rest at the next update), `connector_max_items` (5000 per source). The delta
  cursor moves only when every change was applied.
- **Schedule**: the source's own interval (`refresh_hours`, chosen in the dialog) through the hourly "Document index
  refresh" job, like every folder. A sync that fails (credential refused, service offline) leaves the mirror and
  the index as they were and shows why on the source; it never stops the job.
- **Tests**: `tests/unit/integrations/connectors/test_doc_sync.py` and `tests/unit/knowledge/test_connector_sources.py`
  against the local fake servers of `tests/support/fake_document_services.py` (Graph with delta and the download
  host, Drive with its token endpoint and exports, Confluence); no account was used.

## Catalogue

| Group | Native (written, tested offline) | Planned |
|---|---|---|
| CN-1 documents | Google Workspace (Drive, Docs, Sheets, Slides, Gmail, Calendar, Contacts), Microsoft 365 (Graph: OneDrive, Outlook mail, calendar, contacts), SharePoint (Graph: sites, document libraries), Confluence (Cloud or Data Center: spaces, CQL search, pages), Nextcloud (WebDAV files, unified search, Notes; calendars stay with CalDAV), Dropbox, Box, Paperless-ngx, Joplin, Obsidian (local vault) | |
| CN-2 work | Todoist (API v1), Asana, Trello, ClickUp, Airtable, Baserow | |
| CN-3 dev / infra | Docker, Podman (Engine API on the socket, not the task sandbox), Kubernetes, Proxmox VE, Grafana, Prometheus, Loki, Jenkins, SSH / SFTP (asyncssh: upload, mkdir, remove; allow-listed commands), NAS / SMB (smbprotocol: upload, mkdir, remove); S3 and S3-compatible stores, AWS, Azure, Google Cloud (read-only, signed HTTP, no SDK: see "Cloud") | |
| CN-4 databases | Qdrant, Elasticsearch, OpenSearch (REST), DuckDB, Redis, MySQL / MariaDB, MongoDB (their drivers, imported when called) | |
| CN-5 science / ML | Hugging Face Hub, Zenodo, OSF, Kaggle, MLflow (set_tag the one write), Zotero web library | |
| CN-6 design / automation | Figma (post_comment), n8n (activate / deactivate), Node-RED (inject), MQTT (paho-mqtt: subscribe; publish) | live Blender / FreeCAD bridges: owner decisions |
| CN-7 CRM / commerce | HubSpot (update), Salesforce (SOQL / SOSL, update), Odoo JSON-2 (create, write; never unlink), Stripe and Shopify (read-only always) | |

`catalog.catalogue_rows()` gives each entry's official documentation, authentication, read-only scopes, reads and
writes. scholarly.py (OpenAlex, Crossref, arXiv, PubMed, Semantic Scholar, DBLP) stays the academic agent's; its
request side is tested offline in `tests/unit/domains/science/academic/test_scholarly_requests.py`.

## Tests that need the owner's accounts (not run here)

Each connector's first live call on a real account: one read and, with `writes: true`, one write on a test item.

1. Google: refresh-record exchange, drive_search, drive_export_text, sheet_values, gmail_search, events,
   contacts_search; gmail_draft (a draft only), event_create, sheet_update.
2. Microsoft 365: token exchange on the owner's tenant, drive_root, mail_search ($search quoting), calendar_view.
3. Nextcloud: files_list (PROPFIND 207), file_read, search (OCS envelope), notes.
4. Dropbox, Box: refresh exchange, list / search / read_text.
5. Paperless-ngx, Joplin: search, document / note; document_update, note_create.
6. Todoist, Asana, Trello, ClickUp, Airtable, Baserow: the list reads, one create, one close / update.
7. Qdrant, Elasticsearch, OpenSearch: collections / indices, search, count.
8. Redis, MySQL, MongoDB on the owner's servers (DuckDB is tested for real offline): tables, query, the
   read-only refusals.
9. Docker, Podman: containers, logs on a real socket; Kubernetes with a `view` token; Proxmox with a PVEAuditor
   token; Grafana, Prometheus, Loki, Jenkins reads.
10. Hugging Face (a gated model with a token), Zenodo, OSF, Kaggle (key + account), MLflow (the owner's server;
    set_tag on a test run), Zotero (user and group library); OpenAlex by DOI as `doi:10.x%2Fy` (scholarly.py).
11. Figma (file, images; post_comment on a test file), n8n (workflows; activate a test workflow), Node-RED (flows;
    inject on a test node).
12. HubSpot (search; update a test contact), Salesforce (a fresh access token, then the sign-in through a connected
    app with PKCE: query, describe), Odoo 19+
    (search_read; create on a test model), Stripe with a restricted key (list, search), Shopify with a custom app
    token (products, orders).
13. SSH: the first call to a real server refused with its fingerprint, then accepted after the known_hosts line;
    list / read; one allowed command; upload / remove on a test folder.
14. SMB: a real NAS share (SMB 3, signing on): list / read; upload / remove on a test folder; options.encrypt.
15. MQTT: a real broker (Mosquitto): subscribe to a retained topic; publish on a test topic with writes on; TLS.
16. S3 on AWS, R2, B2 or Wasabi and a local MinIO (buckets, objects, head, get with a range); AWS identity,
    instances, metric_data, costs (one billed call); Azure subscriptions, resources, vm_status, metrics, and Blob
    Storage with each of Shared Key, SAS and Entra ID; Google Cloud buckets, objects, object_read, instances,
    time_series with a viewer service account.
17. The sign-in button with the owner's OAuth clients: Google (Desktop or Web client, redirect
    `http://localhost:<port>/`), Microsoft (a public or web client of the tenant), Dropbox, Box (check that it
    accepts the PKCE parameters it does not document), Salesforce connected app; each then one read.
18. The mail account's OAuth2 sign-in (2026-10-29, `email.auth: oauth2`, engine/security/auth/mail_oauth.py; Settings >
    Integrations > Mail account sign-in): an Outlook.com account (tenant `consumers` or `common`) and a Microsoft 365
    mailbox (the tenant id; SMTP AUTH turned on for the mailbox) with an Entra ID app of platform "Mobile and desktop
    applications" (redirect `http://localhost:<port>/`, no secret) and once with a "Web" app and its secret: sign in,
    read_email (IMAP `AUTHENTICATE XOAUTH2` on outlook.office365.com:993), send_email (smtp.office365.com:587
    STARTTLS, `AUTH XOAUTH2`; Outlook.com may need smtp-mail.outlook.com:587), the email channel's poll and reply, the
    knowledge mailbox sync; a refresh after an hour (the access token's lifetime); revoke the consent and check that
    the doctor shows "sign in again". Gmail with `oauth_provider: google` (a Desktop client, scope
    https://mail.google.com/) once the same way.
19. The document sync (PC-4.5) with real accounts: a OneDrive folder and the whole drive (a delta after a change and
    a deletion; the download address), a SharePoint site's library (site address, library list, a folder), a Google
    Drive folder with a Doc, a Sheet and a large PDF, a Confluence Cloud space (API token + e-mail) and a Data
    Center space (personal access token); then a revoked sign-in shown on the source.
