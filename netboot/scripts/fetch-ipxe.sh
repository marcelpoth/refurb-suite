#!/bin/sh
# Download prebuilt iPXE binaries (first stage handed out over TFTP).
set -e
cd "$(dirname "$0")/../http/ipxe"
for f in undionly.kpxe snponly.efi ipxe.efi; do
  echo "fetching $f"; curl -fsSL -o "$f" "https://boot.ipxe.org/$f"
done
ls -la
