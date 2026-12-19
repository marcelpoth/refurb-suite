#!/bin/sh
# Download wimboot, the iPXE loader for Windows PE.
set -e
cd "$(dirname "$0")/../http/winpe"
curl -fL -o wimboot "https://github.com/ipxe/wimboot/releases/latest/download/wimboot"
ls -la
