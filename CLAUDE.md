# CarlEgid_MCB — project rules

CarlEgid is a standalone application. In CarlEgid there are no persons: there is only the Entity, and its name is
CarlEgid.

Only door to persons (owner, 2026-12-23): the owner's own instance may reach the synthetic persons' container
(`Synthetic_Human/`, a foreign folder with its own git) through two generic, nameless pieces, off by default and
owner-only: the container connector (`extensions.container.url`, loopback only) and the "Talk with" dropdown in the
chat header (CarlEgid = SYSTEM first and default). Everything about the persons ships from the container; CarlEgid's
tree never holds persons' code, texts, settings, data or names, and with nothing configured CarlEgid is as before.

Goal (owner, 2026-11-25):
- an Unsloth-Studio-like base (training, data, Arena, Hub);
- multi-model media (music, speech, images, video);
- RAG and, above all, coding;
- custom agents can be created;
- NO synthetic persons or personality in CarlEgid itself (the container add-on above is the only door), NO domain
  agents.
The owner will give the list of what to trim, rename and adapt.

## Never touch the source repositories
- The repositories this project was cloned from (local git remote `source`, push disabled; their paths are in the
  local memory) are never edited, started, stopped or committed from here. Their `data/` is never read or written.
- Never push to the `source` remote. A useful fix from there may be brought over with `git cherry-pick`.
- This app runs on its own ports: 8780 engine, 8781 interface, 8782 artifacts, 8786 avatar, 8789 MCP. They are set in
  `config/settings.local.yaml`, which is never versioned. Its data stay in `./data`. Never use ports 8770-8779.
- Shared, read only: the models folder `~/00_MODELLI_LLM`, Ollama, ComfyUI, the conda environments (the `carlegid_*`
  environments are links to shared ones). Never delete or move models; downloads only with the owner's OK.

## GitHub
- Private repository `CarlEgid_MCB` on the owner's account, with its own history: the owner is the only author and
  the only contributor. Never push the inherited history.

## Every push is an update (docs/UPDATES.md)
- The installed copies update themselves from GitHub's `main` (Settings > Updates), so every push to it must be a
  good update:
  - raise the version with `python scripts/dev/bump_version.py`;
  - add a section `## <version> - <date>` to `CHANGELOG.md`, in plain words;
  - write a line `- Action: ...` for every manual step (packages, models, settings), and always say it when
    `requirements/` changes;
  - make data migrations automatic, idempotent and readable by the previous version;
  - never force-push `main`.
- `.githooks/pre-push` (`scripts/ci/check_release_notes.py`) refuses a push that breaks these rules. Enable it with
  `git config core.hooksPath .githooks`, and never bypass it without the owner's OK.

## Owner's working rules
- Talk to the owner in Italian. Code, comments and docs are in English.
- Trim step by step: switch a feature off first, delete its code later. Measure start-up time, memory and tests
  before and after each step; never regress.
- Never delete a user file without explicit consent.
- Commits only in the owner's name, with no Co-Authored-By line.
- The private hardware repository ELECTRONIC_NOSE_MCB is never copied here; `CarlEgid_corpo/` stays excluded (never
  `git add -f`).
- No synthetic persons' names in code, docs or history.
