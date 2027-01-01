# CarlEgid on Linux

| File | What it does |
|---|---|
| **`install.sh`** | Installs, repairs or updates CarlEgid: one question, then everything (`--dry-run` only shows the plan) |
| `open_carlegid.sh` | Starts CarlEgid when needed and opens it in its own window |
| `start_carlegid.sh` | Starts CarlEgid and opens the browser |
| `stop_carlegid.sh` | Stops CarlEgid |
| `stop_chats.sh` | Stops the answers being written, CarlEgid keeps running |
| `support/` | `install_desktop.sh` (applications menu, desktop icon, start at login), `install_gnome_overlay.py` (the overlay of the Desktop mode on GNOME), `technician_kit.py` (the Linux technician without internet) |

The installer itself, `scripts/install/setup_carlegid.py`, is the same on every system. The whole guide:
[docs/INSTALL.md](../docs/INSTALL.md).
