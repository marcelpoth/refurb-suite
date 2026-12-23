# Bench workflow

## Statuses

| Status | Set by | Meaning |
|--------|--------|---------|
| received | you (New / bulk intake) | Booked in, label printed |
| wiped | server | Every disk present on the device has a successful wipe certificate |
| inventoried | agent | Specs uploaded |
| tested | agent | Burn-in and functional tests both passed |
| needs_repair | agent / you | A test failed or a part is missing. Blocks Windows install unless forced |
| os_installed | audit script | Windows sealed (or you set it after a Linux install) |
| ready | you | Graded, priced, photographed |
| listed | you (Create shop draft) | Draft product exists in Medusa |
| sold / scrapped | you | Done |

## A machine's day

1. **Intake.** New → fill lot and purchase price → Create. For a pallet: count = 20 → prints 20 labels; stick them on.
   Serial, model and everything else arrive from the agent later, so intake takes seconds per machine.
2. **Wipe.** Netboot → *ShredOS AUTONUKE* (or interactive when you want to keep one drive). Certificate uploads itself.
   The device turns `wiped` once every disk the agent later reports has a certificate. If you wipe before inventory, the
   certificate waits as "unmatched" until the inventory arrives and then links automatically by drive serial.
   Every plan runs *Fast erase* first (NVMe Sanitize / ATA Secure Erase through the drive itself, minutes, NIST
   "Purge") and only falls back to the ShredOS overwrite for drives that refused (frozen SATA security, unsupported).
   The default pipeline (**unattended**: inventory → erase → burn-in → Windows 11) needs nobody at the machine; queue it
   on the device page or pick it in the menu, come back to a sealed Windows. Use *standard* when you want the guided
   functional test (keyboard, screen, ports) and no Windows.
   In a pipeline the stages chain by themselves: before each reboot the agent arms a one-shot UEFI network boot, so the
   machine comes back to PXE even while the disk still holds the previous Windows (the firmware boot order is untouched).
   When a wipe is part of the plan, the inventory stage additionally zeroes the partition tables of the internal disks
   right after uploading, so the old Windows cannot boot at all any more; ShredOS then does the real erasure.
3. **Inventory + tests.** Netboot → *More* → *Inventory + burn-in + functional test* (one run, about 35 minutes),
   or the single steps on the main menu.
   * Inventory: 20 s. Creates the device if it did not exist (scan the label afterwards to merge: the agent sets the serial,
     you set the tag by opening the auto-created device and editing it, or boot with the label's tag typed at the iPXE prompt).
   * Burn-in: stress-ng CPU and RAM with verification, SMART short tests, fio read test on each disk, temperature and clock
     sampling every 15 s. Fails on machine-check errors, SMART problems, >95 °C or heavy throttling. Tunable through kernel
     parameters in `boot.ipxe.template`: `refurb_burnin_minutes`, `refurb_max_temp`, `refurb_disk_write=1`.
   * Functional: the machine opens the guided test in a kiosk browser. Screen colours, every key, touchpad, webcam, mic,
     speakers left/right, USB ports, charger detection, radios, cosmetics note. Pass/fail/skip per step on the machine's own
     keyboard or touchpad. Saved result powers the machine off.
4. **Grade and price.** The device page shows the suggested grade and why (battery, SMART, failed steps). Set the final
   grade, sale price, take photos with the phone (camera button on the page).
5. **Install.** Netboot → *Install Windows 11*. Walk away. Or `linux` plan: install by hand for now.
6. **Ready → shop draft.** *Create shop draft* makes a Medusa draft product with title, Swedish description, specs, grade
   text, the public report link, the CO2e line, SKU = asset tag and the sale price. Add photos and publish in Medusa admin.
   The buyer scans the label on arrival and sees the same report: verdict, every check, the wipe record, the specs.
7. **Sold.** Set status sold (a Medusa order webhook can do this later; the SKU is the asset tag).

## Scanning

The phone's **Scan** page reads the QR label and opens the device. The label QR encodes the device's public report
URL (`PUBLIC_BASE_URL/r/<token>`): the portal's scanner turns it into the device page, a customer's camera app opens
the report. Older labels with `BASE_URL/go?tag=YL-00042` keep working. Typing `42` into any tag field is accepted too.

## Lots and margin

Give every purchase a lot name (`2026-12-blocket-pallet-3`). **Lots** shows per lot: devices, sold count, total bought,
total priced. Good enough to see which sources pay off.

## Unmatched wipes

**Wipes** lists every certificate; those without a device have a Link box. This happens when a drive's serial as printed by
nwipe differs from what lsblk reports (some USB-SATA bridges, some old SSDs). Link once; the status recomputes.

When the inventory has a disk **without** a serial (Dell "RAID on" SATA mode and some controllers hide it from lsblk,
leaving a 16-character model like `SAMSUNG SSD PM87`), a certificate for the machine is matched by model prefix, or to
the only disk in the machine, and the serial and full model name from the certificate are written onto that disk. This
also happens when the device page is opened, so an older mismatch heals itself. The agent now asks smartctl for the
drive's own serial and model, so new inventories carry them from the start.
