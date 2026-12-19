#!/bin/sh
# Update a running Refurb Suite checkout on the server: pull, rebuild the Alpine overlay, and make every
# served file world-readable again (git writes new files with the shell's umask, and the nginx worker
# then gets 403 until the app's init container runs chmod at the next start).
#
#   sh update.sh            # pull + overlay + permissions
#   sh update.sh --restart  # same, then restart the TrueNAS app (needs midclt, i.e. run on TrueNAS)
set -e
cd "$(dirname "$0")"
git pull --ff-only
python3 agent/build-overlay.py
chmod -R a+rX netboot data 2>/dev/null || sudo chmod -R a+rX netboot data
echo "files updated and readable."
echo "Server code (server/, docker-compose*.yml) only takes effect after the app restarts: Apps -> refurb-suite -> Stop, Start."
if [ "$1" = "--restart" ] && command -v midclt >/dev/null 2>&1; then
  app="${APP_NAME:-refurb-suite}"
  midclt call app.stop "$app" >/dev/null && midclt call app.start "$app" >/dev/null && echo "app $app restarted."
fi
