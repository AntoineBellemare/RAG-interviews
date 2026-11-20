#!/bin/bash
# Double-click this file in Finder to install Interview Explorer. It runs install.sh from this folder.
cd "$(dirname "$0")" || exit 1
# Files from a downloaded zip carry a quarantine flag, so macOS asks before opening each one.
# Opening this file already passed that check, so the flag is cleared for the rest of the folder.
xattr -dr com.apple.quarantine . 2>/dev/null || true
if bash ./install.sh; then
  exit 0
fi
echo
echo "The setup stopped before the end. The lines above say why."
echo "Fix that, then double-click Install Interview Explorer again. Finished steps are kept."
echo
read -r -p "Press Enter to close this window. " _
exit 1
