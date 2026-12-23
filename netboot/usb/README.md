# USB boot stick (for machines that will not PXE boot)

Some machines refuse to boot from the network: no PXE option in the firmware, a flaky NIC driver in the
firmware's network stack, or a bench corner without a cable. A USB stick with iPXE on it gives them the same
menu as everything else: iPXE starts from the stick, gets an address by DHCP and chains to the server's
`boot.ipxe`. From there nothing differs: pipelines, ShredOS, the Alpine agent, WinPE all load from the server
over the network as usual (the stick only replaces the firmware's PXE step; the cable is still needed).

What goes on the stick (FAT32, UEFI only, Secure Boot off as for PXE):

```
EFI/BOOT/BOOTX64.EFI    iPXE (ipxe.efi from https://boot.ipxe.org/ipxe.efi, or netboot/ipxe/ipxe.efi if you built one)
autoexec.ipxe           #!ipxe
                        dhcp || goto retry
                        chain http://SERVER_IP:8088/boot.ipxe
```

iPXE reads `autoexec.ipxe` from the root of the filesystem it was started from (iPXE 1.21+). The stick is
therefore just two files; no image writing, no partitioning.

## Make one

Windows (format the stick as FAT32 in Explorer first, then):

```powershell
.\Make-UsbStick.ps1 -Drive E: -ServerIp 10.100.1.215
```

Linux / macOS (stick mounted, for example at /media/usb):

```sh
sh make-usb.sh /media/usb 10.100.1.215
```

Both download `ipxe.efi` from boot.ipxe.org unless a copy is given (`-Ipxe path` / third argument). Check the
download's SHA-256 against the one iPXE publishes if you want to be sure what you boot.

The stick never changes: a new menu, agent or plan is picked up from the server at every boot.
Boot it from the firmware's one-time boot menu (F12 on Dell, F9 on HP, F12 on Lenovo), choose the USB
entry under UEFI. The legacy-BIOS case is not covered by this stick; use `ipxe.usb` from boot.ipxe.org on a
separate stick (`dd` the image), which needs no `autoexec.ipxe` only if DHCP points it at the menu.
