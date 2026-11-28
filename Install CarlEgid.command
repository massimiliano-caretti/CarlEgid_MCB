#!/usr/bin/env bash
# macOS: double-click to install CarlEgid (the same as ./install.sh in Terminal).
cd "$(dirname "$0")" && ./install.sh "$@"
status=$?
echo
read -r -p "Press Enter to close this window. " _
exit $status
