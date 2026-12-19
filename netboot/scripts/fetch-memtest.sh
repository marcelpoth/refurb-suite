#!/bin/sh
# Download Memtest86+ for BIOS and UEFI netboot.
# Since v9 memtest.org ships one hybrid x86_64 binary (Linux boot header + EFI PE) in a single "binaries" zip;
# iPXE boots it with `kernel` on both platforms. It is stored under both names the menu uses.
set -e
cd "$(dirname "$0")/../http/memtest"
VER="${MEMTEST_VERSION:-$(curl -fsSL https://www.memtest.org/ | grep -oE 'v[0-9]+\.[0-9]+/mt86plus_[0-9.]+\.binaries\.zip' | head -1 | sed -E 's#^v([0-9.]+)/.*#\1#')}"
VER="${VER:-9.20}"
f="mt86plus_${VER}.binaries.zip"
echo "fetching $f"; curl -fL -o "$f" "https://www.memtest.org/download/v${VER}/$f"
unzip -o -q "$f" && rm "$f"
bin="$(ls mt86p_*_x86_64 2>/dev/null | head -1)"
[ -n "$bin" ] || { echo "no x86_64 binary in the zip"; ls -la; exit 1; }
cp "$bin" memtest64.bin && cp "$bin" memtest64.efi
rm -f mt86p_*
ls -la
