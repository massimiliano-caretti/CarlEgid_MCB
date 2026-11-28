#!/usr/bin/env bash
# =====================================================================
#  Installs CarlEgid as a desktop application:
#   - launcher in the applications menu (opens CarlEgid in a dedicated window)
#   - automatic start of the engine at login (without opening windows)
#  Usage:  scripts/install/install_desktop.sh            (installs)
#          scripts/install/install_desktop.sh --remove   (removes)
#  Linux: .desktop launcher + XDG autostart. macOS: ~/Applications/CarlEgid.command
#  (double-click in Finder) + a LaunchAgent that starts the engine at login.
# =====================================================================
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APPS_DIR="$HOME/.local/share/applications"
AUTOSTART_DIR="$HOME/.config/autostart"
LAUNCHER="$APPS_DIR/carlegid.desktop"
AUTOSTART="$AUTOSTART_DIR/carlegid-engine.desktop"
OPEN_SCRIPT="$PROJECT_DIR/scripts/launch/open_carlegid.sh"

if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
    MAC_LAUNCHER="$HOME/Applications/CarlEgid.command"
    AGENT="$HOME/Library/LaunchAgents/com.carlegid.engine.plist"
    if [ "${1:-}" = "--remove" ]; then
        launchctl unload "$AGENT" >/dev/null 2>&1 || true
        rm -f "$MAC_LAUNCHER" "$AGENT"
        "$PROJECT_DIR/scripts/install/install_cli.sh" --remove || true
        echo "Launcher and login item removed."
        exit 0
    fi
    mkdir -p "$HOME/Applications" "$HOME/Library/LaunchAgents"
    printf '#!/usr/bin/env bash\nexec "%s"\n' "$OPEN_SCRIPT" > "$MAC_LAUNCHER"
    chmod +x "$MAC_LAUNCHER" "$OPEN_SCRIPT"
    cat > "$AGENT" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>com.carlegid.engine</string>
    <key>ProgramArguments</key>
    <array><string>$PROJECT_DIR/scripts/launch/start_carlegid.sh</string><string>--no-browser</string></array>
    <key>RunAtLoad</key><true/>
</dict>
</plist>
PLIST
    "$PROJECT_DIR/scripts/install/install_cli.sh" || echo "Warning: the carlegid terminal command could not be installed."
    echo "Installed: open ~/Applications/CarlEgid.command. The engine will start by itself at the next login."
    exit 0
fi

if [ "${1:-}" = "--remove" ]; then
    rm -f "$LAUNCHER" "$AUTOSTART"
    "$PROJECT_DIR/scripts/install/install_cli.sh" --remove || true
    echo "Launcher and autostart removed."
    exit 0
fi

mkdir -p "$APPS_DIR" "$AUTOSTART_DIR"

cat > "$LAUNCHER" <<DESKTOP
[Desktop Entry]
Type=Application
Name=CarlEgid
Comment=Local agentic assistant
Exec="$OPEN_SCRIPT"
Icon=$PROJECT_DIR/interface/assets/carlegid-512.png
Terminal=false
Categories=Utility;Development;
StartupWMClass=carlegid
DESKTOP

cat > "$AUTOSTART" <<DESKTOP
[Desktop Entry]
Type=Application
Name=CarlEgid (engine)
Comment=Starts the CarlEgid engine at login
Exec="$PROJECT_DIR/scripts/launch/start_carlegid.sh" --no-browser
Icon=$PROJECT_DIR/interface/assets/carlegid-512.png
Terminal=false
X-GNOME-Autostart-enabled=true
NoDisplay=true
DESKTOP

chmod +x "$LAUNCHER" "$OPEN_SCRIPT"
update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
# Terminal command `carlegid` (ask / chat / run) in ~/.local/bin
"$PROJECT_DIR/scripts/install/install_cli.sh" || echo "Warning: the carlegid terminal command could not be installed."
echo "Installed: look for 'CarlEgid' among the applications. The engine will start by itself at the next login."
