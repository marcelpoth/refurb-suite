#!/bin/sh
# Fetch every third-party boot file. Run on the server (Linux) or inside a container:
#   docker run --rm -it -v "$PWD":/w -w /w/netboot/scripts alpine:3.21 sh -c \
#     'apk add --no-cache curl jq p7zip unzip tar python3 >/dev/null && sh fetch-all.sh'
set -e
cd "$(dirname "$0")"
for s in fetch-ipxe.sh fetch-shredos.sh fetch-alpine.sh fetch-memtest.sh fetch-wimboot.sh; do
  echo "=== $s"; sh "$s" || echo "!!! $s failed, continue with the rest"
done
echo "=== building agent overlay"; sh ../../agent/build-overlay.sh
echo "Done. WinPE files (BCD, boot.sdi, boot.wim) are built on a Windows PC: see windows/README.md"
