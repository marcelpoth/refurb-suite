#!/bin/sh
# Download prebuilt iPXE binaries (first stage handed out over TFTP). Only needed for PXE_MODE=dnsmasq.
set -e
cd "$(dirname "$0")/../http/ipxe"
echo "fetching undionly.kpxe"; curl -fsSL -o undionly.kpxe https://boot.ipxe.org/undionly.kpxe
for f in snponly.efi ipxe.efi; do
  echo "fetching $f"; curl -fsSL -o "$f" "https://boot.ipxe.org/x86_64-efi/$f"
done
ls -la
