# CarlEgid on Windows

| File | What it does |
|---|---|
| **`Install CarlEgid.cmd`** | Double-click to install, repair or update CarlEgid: one question, then everything |
| `open_carlegid.cmd` | Starts CarlEgid when needed and opens it in its own window |
| `start_carlegid.cmd` | Starts CarlEgid and opens the browser |
| `stop_carlegid.cmd` | Stops CarlEgid |
| `support/` | What the files above run, and `install_shortcuts.ps1` (Start menu, start at login) |
| `winget/` | Templates of the winget package, filled at a release |

The installer itself, `scripts/install/setup_carlegid.py`, is the same on every system. The whole guide:
[docs/INSTALL.md](../docs/INSTALL.md).
