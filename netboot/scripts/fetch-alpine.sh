#!/bin/sh
# Download the Alpine netboot kernel, initramfs and module image used by the bench agent.
set -e
VER="${ALPINE_VERSION:-3.21}"
cd "$(dirname "$0")/../http/alpine"
BASE="https://dl-cdn.alpinelinux.org/alpine/v${VER}/releases/x86_64/netboot"
for f in vmlinuz-lts initramfs-lts modloop-lts; do
  echo "fetching $f"; curl -fL -o "$f" "$BASE/$f"
done
echo "$VER" > VERSION
ls -la
