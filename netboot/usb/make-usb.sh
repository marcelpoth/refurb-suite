#!/bin/sh
# Put iPXE and an autoexec that chains to the Refurb Suite menu on a FAT32 USB stick (UEFI).
#   sh make-usb.sh /media/usb 10.100.1.215 [path/to/ipxe.efi] [http port, default 8088]
set -e
MOUNT="${1:?mount point of the FAT32 stick}"
SERVER="${2:?server IP}"
IPXE="${3:-}"
PORT="${4:-8088}"
[ -d "$MOUNT" ] || { echo "$MOUNT is not a directory"; exit 1; }
mkdir -p "$MOUNT/EFI/BOOT"
if [ -n "$IPXE" ]; then
  cp "$IPXE" "$MOUNT/EFI/BOOT/BOOTX64.EFI"
else
  echo "downloading ipxe.efi from boot.ipxe.org ..."
  if command -v curl >/dev/null 2>&1; then curl -fsSL -o "$MOUNT/EFI/BOOT/BOOTX64.EFI" https://boot.ipxe.org/ipxe.efi
  else wget -q -O "$MOUNT/EFI/BOOT/BOOTX64.EFI" https://boot.ipxe.org/ipxe.efi; fi
fi
cat > "$MOUNT/autoexec.ipxe" <<IPXE
#!ipxe
# Refurb Suite USB boot: get an address, then load the bench menu from the server.
:retry
dhcp || goto retry
chain --autofree http://$SERVER:$PORT/boot.ipxe || goto failed
:failed
echo Could not load http://$SERVER:$PORT/boot.ipxe - is the cable in and the server up?
sleep 5
goto retry
IPXE
sync
echo "done: $(ls -l "$MOUNT/EFI/BOOT/BOOTX64.EFI" | awk '{print $5}') bytes of iPXE, menu http://$SERVER:$PORT/boot.ipxe"
