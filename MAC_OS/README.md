# CarlEgid on macOS

Written for macOS and checked by tests on Linux; not tried yet on a real Mac.

| File | What it does |
|---|---|
| **`Install CarlEgid.command`** | Double-click to install, repair or update CarlEgid: one question, then everything |
| `CarlEgid.command` | Double-click to start CarlEgid when needed and open it in its own window |
| `homebrew/` | Template of the Homebrew formula and the launcher it installs, filled at a release |

The installer itself, `scripts/install/setup_carlegid.py`, is the same on every system; the first step of it is shared
with Linux (`LINUX/install.sh`). The whole guide: [docs/INSTALL.md](../docs/INSTALL.md).
