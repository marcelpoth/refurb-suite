#!/bin/sh
# Download the latest ShredOS release and extract the single kernel file (boot/shredos) for netboot.
# Needs: curl, jq, and 7z (p7zip) or bsdtar. On Alpine: apk add curl jq p7zip libarchive-tools
set -e
cd "$(dirname "$0")/../http/shredos"
API=https://api.github.com/repos/PartialVolume/shredos.x86_64/releases/latest
echo "looking up latest ShredOS release..."
URL=$(curl -fsSL "$API" | jq -r '.assets[] | select(.name | test("x86-64.*\\.iso$")) | .browser_download_url' | head -1)
[ -n "$URL" ] || { echo "no ISO asset found; check $API"; exit 1; }
echo "downloading $URL"
curl -fL -o shredos.iso "$URL"
rm -rf extract && mkdir extract
if command -v 7z >/dev/null 2>&1; then 7z x -oextract shredos.iso >/dev/null
elif command -v bsdtar >/dev/null 2>&1; then (cd extract && bsdtar -xf ../shredos.iso)
else echo "need 7z or bsdtar to extract the ISO"; exit 1; fi
KERNEL=$(find extract -type f \( -name shredos -o -name bzImage -o -name 'shredos-*' \) | head -1)
[ -n "$KERNEL" ] || { echo "kernel not found in ISO; contents:"; find extract -type f | head -50; exit 1; }
cp "$KERNEL" shredos
rm -rf extract shredos.iso
echo "$URL" > VERSION
ls -la
echo "ShredOS kernel ready: $(du -h shredos | cut -f1)"
