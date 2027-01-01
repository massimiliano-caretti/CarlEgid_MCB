#!/usr/bin/env bash
# macOS: double-click to install CarlEgid (the same installer as LINUX/install.sh, started in Terminal).
cd "$(dirname "$0")/.." && LINUX/install.sh "$@"
status=$?
echo
read -r -p "Press Enter to close this window. " _
exit $status
