#!/usr/bin/env bash
# =====================================================================
#  Installs CarlEgid as a desktop application:
#   - launcher in the applications menu (opens CarlEgid in a dedicated window)
#   - automatic start of the engine at login (without opening windows)
#   - with --desktop-icon, also an icon on the desktop that opens CarlEgid in a tab of the default browser
#  Usage:  scripts/install/install_desktop.sh [--desktop-icon]   (installs)
#          scripts/install/install_desktop.sh --remove           (removes all of it, the desktop icon too)
#  Linux: .desktop launcher + XDG autostart (+ <desktop folder>/carlegid.desktop, marked trusted for GNOME's desktop
#  icons). macOS: ~/Applications/CarlEgid.command (double-click in Finder) + a LaunchAgent that starts the engine at
#  login (+ ~/Desktop/CarlEgid.command).
# =====================================================================
set -euo pipefail
REMOVE=0; DESKTOP_ICON=0
for arg in "$@"; do
    case "$arg" in
        --remove) REMOVE=1 ;;
        --desktop-icon) DESKTOP_ICON=1 ;;
        *) echo "Unknown option: $arg (use --desktop-icon or --remove)" >&2; exit 2 ;;
    esac
done

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
APPS_DIR="$HOME/.local/share/applications"
AUTOSTART_DIR="$HOME/.config/autostart"
LAUNCHER="$APPS_DIR/carlegid.desktop"
AUTOSTART="$AUTOSTART_DIR/carlegid-engine.desktop"
OPEN_SCRIPT="$PROJECT_DIR/scripts/launch/open_carlegid.sh"
ICON="$PROJECT_DIR/interface/assets/carlegid-512.png"

if [ "$(uname -s 2>/dev/null)" = "Darwin" ]; then
    MAC_LAUNCHER="$HOME/Applications/CarlEgid.command"
    AGENT="$HOME/Library/LaunchAgents/com.carlegid.engine.plist"
    MAC_DESKTOP_ICON="$HOME/Desktop/CarlEgid.command"
    if [ "$REMOVE" = 1 ]; then
        launchctl unload "$AGENT" >/dev/null 2>&1 || true
        rm -f "$MAC_LAUNCHER" "$AGENT" "$MAC_DESKTOP_ICON"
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
    if [ "$DESKTOP_ICON" = 1 ]; then
        printf '#!/usr/bin/env bash\nexec "%s" --tab\n' "$OPEN_SCRIPT" > "$MAC_DESKTOP_ICON"
        chmod +x "$MAC_DESKTOP_ICON"
        echo "Desktop icon: ~/Desktop/CarlEgid.command opens CarlEgid in a tab of the default browser."
    fi
    echo "Installed: open ~/Applications/CarlEgid.command. The engine will start by itself at the next login."
    exit 0
fi

# The desktop folder of this user (XDG: ~/Scrivania in Italian, ~/Desktop in English)
DESKTOP_DIR="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
[ -n "$DESKTOP_DIR" ] && [ "$DESKTOP_DIR" != "$HOME" ] || DESKTOP_DIR="$HOME/Desktop"
DESKTOP_FILE="$DESKTOP_DIR/carlegid.desktop"

if [ "$REMOVE" = 1 ]; then
    rm -f "$LAUNCHER" "$AUTOSTART" "$DESKTOP_FILE"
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
Icon=$ICON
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
Icon=$ICON
Terminal=false
X-GNOME-Autostart-enabled=true
NoDisplay=true
DESKTOP

chmod +x "$LAUNCHER" "$OPEN_SCRIPT"
update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
# Terminal command `carlegid` (ask / chat / run) in ~/.local/bin
"$PROJECT_DIR/scripts/install/install_cli.sh" || echo "Warning: the carlegid terminal command could not be installed."
if [ "$DESKTOP_ICON" = 1 ]; then
    mkdir -p "$DESKTOP_DIR"
    cat > "$DESKTOP_FILE" <<DESKTOP
[Desktop Entry]
Version=1.0
Type=Application
Name=CarlEgid
Comment=Open CarlEgid in a tab of the default browser
Exec="$OPEN_SCRIPT" --tab
Icon=$ICON
Terminal=false
Categories=Utility;Development;
DESKTOP
    chmod +x "$DESKTOP_FILE"
    # GNOME's desktop icons (Desktop Icons NG) launch only a trusted, executable .desktop file
    gio set "$DESKTOP_FILE" metadata::trusted true >/dev/null 2>&1 || true
    echo "Desktop icon: $DESKTOP_FILE opens CarlEgid in a tab of the default browser."
fi
echo "Installed: look for 'CarlEgid' among the applications. The engine will start by itself at the next login."
