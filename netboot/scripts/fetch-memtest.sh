#!/bin/sh
# Download Memtest86+ binaries for BIOS and UEFI netboot.
set -e
cd "$(dirname "$0")/../http/memtest"
VER="${MEMTEST_VERSION:-7.20}"
for kind in bin efi; do
  f="mt86plus_${VER}.${kind}.zip"
  echo "fetching $f"; curl -fL -o "$f" "https://www.memtest.org/download/v${VER}/$f"
  unzip -o -q "$f" && rm "$f"
done
ls -la
echo "files should be memtest64.bin and memtest64.efi; rename if the release names differ"
