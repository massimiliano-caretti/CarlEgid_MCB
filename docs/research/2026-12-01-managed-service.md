# A managed CarlEgid service, and the phone app (2026-12-01)

Owner's decisions of 2026-12-01: **F129**, a hosted service with accounts, is documented here and nothing is coded
until he decides; **F128**, the phone uses the installable web app (PWA), no native app. Part 1 says what a hosted
service would take; part 2 is the check of the PWA.

## Part 1. F129: what a hosted service would take

### 1. Where CarlEgid stands today
CarlEgid is built to run on **one computer of its owner**, for the people of his network. Three rules of the code say
so, and a hosted service would have to change each of them on purpose:

- **Requests from the Internet are refused** (`engine/security/auth/access_policy.py`): only this computer, private
  network addresses and the peers of the owner's VPN (`engine/integrations/remote_access.py`) get in.
- **Whoever sits at the computer is the owner**, with every power: shell, desktop, any file, settings, backups. An
  account with the `admin` role has the same powers from the network. On a rented server this means: an admin is
  root of the server.
- **One process, one GPU, one household** (`docs/SCALE_OUT.md`): a turn, its stream and its permission dialogs live in
  that process; `max_parallel_turns` (3) and the model queue are per process.

### 2. What already helps
| Need | Already in CarlEgid |
|---|---|
| Accounts | users with roles (`user_store.py`), invite codes, `remote_registration` / `registration_invites`, groups |
| Strong sign-in | TOTP second step, OpenID Connect (Google, Microsoft, Keycloak...), LDAP, SCIM provisioning, API keys, limited failed attempts, sessions that end |
| Separate data per user | a network user has his own chats, memory, documents and generations; no computer access; public sites only |
| Deleting an account | `account_cleanup.py` removes all of a user's data (the action log stays) |
| Fair use | `max_turns_per_user`, `network_heavy_jobs_per_user`, speech and audio size limits, the model queue |
| Running behind a proxy | `server.trusted_proxy` (X-Forwarded-For), host checks against DNS rebinding |
| Packaging | `scripts/install/docker/` (compose files for NVIDIA, ROCm, Intel; health check) |
| Sandboxing | bubblewrap with its own PID namespace, an optional rootless container backend (`doctor_container.py`) |
| Backups, audit | daily encrypted backups of `data/` (`backup:`), a chained audit log (`audit_chain.py`) |
| Usage figures | per-account tokens and an estimated cost (`usage_stats.py`, FEAT-21) |
| AI disclosure | network users are told they talk to an AI system (`network_ai_disclosure`) |
| Updates | Settings > Updates from GitHub `main`, automatic idempotent migrations (`docs/UPDATES.md`) |

### 3. Three ways to host, from the simplest
1. **One instance per customer (recommended if it is ever done).** Each customer (a person, a family, a team) gets
   their own container from `scripts/install/docker/`, their own `data/` volume and their own sub-domain. Isolation is
   the container's, not CarlEgid's code: a bug in CarlEgid cannot show one customer's data to another. The customer's
   admin is admin of their container only. Little code: a "hosted" profile of the settings (computer powers off for
   everybody: no desktop, no host shell, the sandboxed shell only) and a small script that creates, updates and
   deletes instances. Cost: one model per instance, so a GPU is rarely shared well.
2. **One shared instance, many accounts.** Cheaper on the GPU (one model loaded for everybody), but the whole
   isolation rests on CarlEgid's code: every store, file path and tool must check the user; one mistake leaks data.
   It also needs the Internet rule opened and the scale-out steps 1 and 2 of `docs/SCALE_OUT.md` (leases, claims,
   PostgreSQL) as soon as one process is not enough. Not advised.
3. **Bring your own server.** No hosting by the owner: a one-click template (compose file plus a guide) that a person
   starts on their own cloud account. The owner keeps no data and runs nothing; this is today's model, made easier.

### 4. Without billing
The owner asked for options that need no payments system:

- **Invite only, the owner pays.** Way 1 or the owner's own computer, for friends or a team, with invite codes
  (`registration_invites: true`). Simple; the cost and the legal duties are the owner's.
- **The VPN of today.** Each new person joins the owner's Tailscale/WireGuard network and signs in: already works,
  nothing is exposed to the Internet. The best fit for a household or a small team.
- **Bring your own server** (way 3): each person pays their cloud provider directly; the owner bills nobody.
- **Bring your own model key.** A hosted instance without a GPU that uses each user's own API endpoint
  (`expert_endpoint` style): cheap to host, but the "local" promise is gone.

### 5. Security work before any public address
- Open the Internet rule only in a hosted profile, never by default; behind a TLS proxy named in `trusted_proxy`, with
  a real certificate (Let's Encrypt) instead of the local authority.
- In that profile: no `admin` from the Internet, computer powers off, the shell and the code tools only in the
  container sandbox, network access of the sandbox limited, no MCP servers that run local programs unless sandboxed.
- Sign-in: failed attempts are already limited per address and per user name (password, OIDC, SCIM) and sessions
  already end (14 days unused, 30 days at most). Missing: TOTP or OIDC made compulsory, and a password reset by
  e-mail (today only an admin resets a password).
- Abuse limits per account: tokens per day, storage quota, uploads size, generation jobs (only per-turn limits today).
- An external review (penetration test) before the first public user.

### 6. Updates
Today each copy updates itself from GitHub `main`. Hosted, the operator does it instead: one image per version
(`CARLEGID_TAG`), instances updated one by one with a backup before each, and a way back to the previous image. The
migrations are already automatic, idempotent and readable by the previous version, which is what a rolling update
needs.

### 7. Costs (orders of magnitude, December 2026; check the prices before any decision)
- A rented server with one 24 GB GPU: a few hundred euros a month; it serves a handful of active users at a time with
  a 9B model (each instance of way 1 wants its own GPU memory).
- A small CPU server for way 3's guide, or for "bring your own key": tens of euros a month.
- Not money but time: monitoring, backups off the server, incidents, support, abuse reports, account deletion
  requests.

### 8. Legal duties (Italy / EU)
Hosting other people's data makes the owner a data controller (GDPR): a privacy notice, a contract with the hosting
provider (DPA), data kept in the EU (the simplest choice), export and deletion on request (deletion exists), a data
breach reported to the authority within 72 hours.
The EU AI Act asks to tell users they talk to an AI (done) and to mark generated media. Terms of use and a way to
report abuse are needed before strangers sign up.

### 9. Risks
- **A data leak between customers** (way 2): the biggest one; way 1 avoids it by design.
- **The agent's tools on a public server**: shell, code, downloads, MCP. A prompt-injected page could make the agent
  act on the server; only the container sandbox with limited network stops it.
- **GPU cost against few users**: one GPU per few users does not pay for itself without billing.
- **Support and legal load** for one person.
- **Drift from the product**: CarlEgid's strength is local and private; a service pulls the other way.

### 10. Advice
Stay as today: one copy per owner, reached from the phone through the VPN, installed as a PWA. If a hosted offer is
wanted later, start with way 3 (a guide and a compose template, no data held), then way 1 for invited people; never
way 2. No code is written until the owner decides.

## Part 2. F128: the PWA check

What is there (checked 2026-12-01):

- `interface/manifest.webmanifest`: name, standalone display, scope and start `/`, icons 192 and 512; linked from
  `index.html` with an Apple touch icon and two `theme-color` metas (dark and light). The interface server sends it as
  `application/manifest+json`.
- `interface/service-worker.js`, registered by `js/main.js`: app files network first (the cached copy only when the
  interface server does not answer), versioned vendor files cache first, engine calls never through it, a sign-in
  query never cached; Web Push notifications that open the related chat.
- Install needs a secure page: HTTPS on the network with CarlEgid's local authority (`docs/LOCAL_CERTIFICATE.md`,
  QR codes in Settings > Users and network), or the VPN.
- Offline: after a first visit the cached app opens and says the engine is not reachable.

Small gaps fixed now (manifest only, no behaviour change):

- An explicit `"id": "/"`: the same identity the browsers already computed from `start_url`, now fixed if
  `start_url` ever changes.
- `theme_color` and `background_color` were `#171717` / `#212121`, an older palette; now `#262624`, the dark
  background of `css/tokens.css` and of the dark `theme-color` meta, so the splash screen and the title bar match the
  app.
- The icon purpose `"any maskable"` (which the manifest spec advises against) split into an `any` entry and a
  `maskable` entry. Measured: the logo of `carlegid-512.png` reaches 149 px from the centre, inside the 205 px safe
  zone of a maskable icon, so the phone's round or square mask never cuts it.

Gaps left (small, each for the owner to choose):

- **The "engine not reachable" message** says "start it with scripts/launch/start_carlegid.sh", which means nothing
  on a phone. A phone wording ("CarlEgid's computer is off or out of reach") needs a new string in every language.
- **No offline page for a first visit**: with nothing cached and no network the browser shows its own error. Rare
  (the phone has visited once to install); a precached `offline.html` would cover it.
- **The certificate must be trusted** for the install and for the service worker: browsers turn the service worker
  off on a page with a certificate warning. The local authority does it once per device; without it the PWA does
  not install.
- **No app shortcuts or screenshots** in the manifest (a "New chat" shortcut on a long press of the icon, a richer
  install dialog on Android). Optional.
- **To check on a real device** (not possible from here): sign-in and session kept after the app is closed and
  reopened, Web Push on Android and on an iPhone with the app installed (iOS 16.4 or later), the microphone in the
  installed app.
