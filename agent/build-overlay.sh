#!/bin/sh
# Thin wrapper: the real work is in build-overlay.py (needs python3, present on the server and in the fetch-all container).
exec python3 "$(dirname "$0")/build-overlay.py" "$@"
