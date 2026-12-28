# Refurb Suite

Everything a small used-computer refurbisher needs on one LAN server: a netboot menu for the bench,
automatic data-wipe certificates (drive secure erase first, overwrite as fallback), hardware inventory that the
machines upload themselves, burn-in and guided functional tests, unattended Windows 11 installs, grading, QR labels
that open a public test report for the buyer, and a one-click draft product in the Medusa webshop.

```
                    ┌──────────────────────── bench LAN ─────────────────────────┐
  laptop boots ───▶ │ PXE  ▶ iPXE menu ▶ ShredOS      ──wipe cert──▶             │
  from network      │              ▶ Alpine agent  ──specs/tests──▶  inventory   │ ◀── phone / browser
                    │              ▶ WinPE + Setup ──status──────▶  API + DB     │ ──draft──▶ Medusa shop
                    └────────────────────────────────────────────────────────────┘
```

## What is in here

| Folder      | What                                                                                           |
|-------------|------------------------------------------------------------------------------------------------|
| `server/`   | Inventory API + web app (FastAPI, PostgreSQL). Devices, components, wipe records, tests, labels, Medusa export. |
| `docker-compose.truenas.yml` | Variant for TrueNAS custom apps (no builds, no Samba, chains from netboot.xyz). |
| `update.sh` | Pull + rebuild overlay + fix file permissions on the server (see docs/truenas.md, Updating) |
| `netboot/`  | Proxy-DHCP/TFTP (dnsmasq), iPXE menu, nginx file server with Alpine package cache and HTTPS front, SMB share for Windows Setup, ShredOS post-wipe hook, download scripts. |
| `agent/`    | The Alpine Linux bench agent: inventory collection, burn-in, browser kiosk for the functional test. Packaged as an Alpine overlay, no custom ISO. |
| `windows/`  | WinPE build script, driver pack downloaders. The WinPE deploy script, unattend template and audit script are served from `netboot/http/windows/`. |
| `docs/`     | Setup guide, bench workflow, Windows deployment details, and the list of things only you can do. |

## Quick start

1. Copy `.env.example` to `.env`, set `SERVER_IP` to the fixed LAN IP of the server.
2. `docker compose up -d --build`  → web app on `http://SERVER_IP:8000`, HTTPS on 443, netboot on 80/TFTP/proxy-DHCP.
3. Fetch the boot files (run on the server):
   ```sh
   docker run --rm -it -v "$PWD":/w -w /w/netboot/scripts alpine:3.21 sh -c \
     'apk add --no-cache curl jq p7zip unzip tar python3 >/dev/null && sh fetch-all.sh'
   ```
4. Turn off Secure Boot on a bench machine, boot it from the network, pick **Inventory**. It shows up in the web app.
5. For Windows installs, build WinPE once on a Windows PC (`windows/winpe/Build-WinPE.ps1`) and drop the extracted Windows 11 ISO in `netboot/smb/win11`. See `docs/windows.md`.

Full details: [docs/setup.md](docs/setup.md). Running it as a TrueNAS app: [docs/truenas.md](docs/truenas.md). What you must do yourself: [docs/your-todo.md](docs/your-todo.md).

## Bench workflow

```
book in (QR label) → Wipe (ShredOS) → Inventory + Burn-in + Functional (one boot) → grade & price → Install Windows → Ready → Shop draft → Sold
```

Computers bought through Yardlo's Medusa admin ("Begagnat inköp" purchase orders) can be booked in in one go:
**Lots → Import purchase from Medusa** with the order reference (`PO-202612-0001`) creates one device per computer in a
lot named after the order, with the model text, the price paid (excl. VAT) and the serial numbers the seller sent, so
the inventory boot finds them by serial. Running it again only adds what is missing. Uses the same
`REFURB_MEDUSA_URL` / `REFURB_MEDUSA_API_KEY` as the shop draft.

Each step reports into the inventory on its own; statuses move automatically (received → wiped → inventoried → tested → os_installed), and the operator sets ready/listed/sold. A failing test parks the machine in `needs_repair` and blocks the Windows install until someone overrides.

## Condition report (PDF)

Every device page has a **Condition report (PDF)** button (`/devices/<tag>/report.pdf`, also `/api/devices/<tag>/report.pdf`).
The report is what you hand to a buyer, or keep as proof of the state a machine left the workshop in:

- machine and component list with serial numbers and SMART/battery health,
- data erasure: one row per disk with method, verification, date and result, the SHA-256 of every certificate, and the
  nwipe certificates themselves appended as an appendix,
- the latest burn-in (peak temperature, throttling, disk speeds, problems) and functional test (every step with notes),
- Windows installation records, photos with captions, notes and the full status history.

Each report gets an ID (`<tag>-<date>-<time>`), is stored under `data/reports/`, and its SHA-256 is written into the
device history, so a copy handed over later can be checked against the original. Language: `REPORT_LANGUAGE=sv|en`
in `.env`, or `?lang=en` on the URL for a single report.

## Customer datasheet behind the QR label

Every device has a public page, `/r/<token>` (token = 12 random characters stored on the device), that the label's QR
code opens: a datasheet for the buyer. Manufacturer, model, type, serial; processor, memory with module count, storage
with bus type and model, graphics, screen, network cards, Bluetooth, camera, TPM 2.0, Secure Boot, the installed
Windows edition with date and activation state; the cosmetic grade, battery capacity on laptops, the test date and the
result in one line listing what was checked, and a remark per check that was not a plain pass. `WARRANTY_TEXT` adds a
warranty row. The same rows come as a PDF at `/r/<token>/datasheet.pdf` and, in the portal, at
`/devices/<tag>/datasheet.pdf` (the "Datasheet" button on the device page) to attach to the order mail. Swedish by
default, `?lang=en` for English, `REPORT_LANGUAGE` sets the default.

The datasheet carries no prices, no lot, no erasure records, no asset tag and nothing that points at our systems:
the PDF has no QR code, no web address and no portal link, only the machine facts and the company footer. The condition report with the
erasure certificates attached stays portal-only (`/devices/<tag>/report.pdf`).

The portal's own scanner recognises the same URL and opens the device page, so one label serves the technician and the
buyer. Set `PUBLIC_BASE_URL` to the address customers can reach (for example `https://report.yardlo.se`) and expose only
`/r/` and `/static/` through your reverse proxy: the rest of the portal has no login. The link is also put in the Medusa
product description and on the condition report.

Emissions: the Medusa description and the condition report state the CO2e a reuse avoids. The figures come from the
Cranfield University study of remanufactured laptops (331 kg to make a new laptop, 21 kg to refurbish one) and are
marked as a study average, not a measurement; `CO2E_NEW_DEVICE_KG` / `CO2E_REFURBISHED_DEVICE_KG` override them.

## Fast erase (NVMe Sanitize, ATA Secure Erase)

Every plan with a wipe now runs **Fast erase** before ShredOS: the Alpine agent asks each internal drive to erase itself
with its own command, NVMe Sanitize (block erase, else crypto erase), NVMe Format with secure-erase settings, or ATA
Secure Erase (enhanced when offered). That takes minutes instead of hours and is NIST SP 800-88 "Purge" rather than the
"Clear" of an overwrite. The agent writes random data to 64 sampled blocks across the drive (plus first and last) just
before the erase and reads them back afterwards. It only records success when all are blank (0x00 or 0xFF), or, after a
crypto erase, when every one has changed. One
record per drive is posted to `POST /api/ingest/wipe`, stored as a text certificate under `data/certificates/` and linked to
the disk like a ShredOS certificate.

When every disk has a certificate after this stage, the ShredOS stage is marked done and skipped. A drive the command
could not handle (SATA security *frozen* by the firmware, which most Dell/HP BIOSes do at boot; unsupported; command
failed; verification failed) is left for ShredOS, which overwrites it as before. `refurb_unfreeze=1` on the Alpine
kernel line lets the agent try a 10 s suspend-to-RAM to unfreeze SATA drives; off by default because an unattended
machine that does not come back from suspend stalls the pipeline. The *Fast erase* entry on the menu runs the same thing
for one machine without a plan.

## USB boot stick

For machines that cannot PXE boot, `netboot/usb/` makes a two-file UEFI stick (iPXE plus an `autoexec.ipxe` that chains
to the server's menu). Everything still loads from the server; the stick only replaces the firmware's network boot step.
`Make-UsbStick.ps1 -Drive E: -ServerIp 10.100.1.215` on Windows, `make-usb.sh /media/usb 10.100.1.215` on Linux.

## Pipeline (automatic stage sequence)

Instead of booting the machine once per task, pick a **Pipeline** entry in the menu (or queue one on the
device page in the web app) and leave the machine alone. Stages run in order across reboots:

| Plan | Stages |
|---|---|
| **unattended** (default) | inventory → fast erase → ShredOS wipe (skipped when fast erase certified every disk) → burn-in → Windows 11 install. Nobody needed at the machine; the keyboard-driven functional test is skipped |
| standard | inventory → fast erase → ShredOS wipe → burn-in → functional test |
| standard_windows | … → Windows 11 install (needs an OEM key or a purchased key on the device) |
| wipe_test | inventory → fast erase → ShredOS wipe → burn-in (no human needed at the machine) |
| test_only | inventory → burn-in → functional test |

How it works: the boot menu first asks `GET /api/boot/next?serial=<system serial>`. While the machine has
an unfinished plan the answer is a small iPXE snippet that jumps straight to the pending stage; otherwise
the menu appears as usual. Each stage reports to `POST /api/plan/advance` when it is done and reboots if
more stages follow, or powers off at the end. A failed stage (bad RAM, failed wipe upload, failed functional
test) **halts** the plan with the reason shown on the device page, and the machine powers off. The wipe stage
counts as done only when every disk the inventory saw has a successful certificate on the server: a ShredOS that
found no drive (RAID/VMD mode) halts the plan instead of handing an unwiped disk to burn-in or Windows.

In every plan that contains a wipe, the inventory stage also makes the disks unbootable as soon as the inventory is
uploaded (partition tables and the first 64 MiB zeroed with `wipefs` and `dd`; USB and removable drives are never
touched). The firmware then finds no "Windows Boot Manager" to fall back to. This is not the erasure: ShredOS still
wipes the whole drive and writes the certificate. Plans without a wipe (*test_only*) leave the disk alone.

Boot order: on UEFI machines the network entry only has to *exist* (UEFI network stack / PXE enabled), not be first.
Before every pipeline reboot the agent arms a one-shot network boot (`efibootmgr -n`, the firmware's BootNext), so a
disk that still holds the previous owner's Windows cannot hijack the reboot between inventory and the wipe. The
result ("next boot armed to Boot0003 UEFI: IP4 ...") is shown under the pipeline on the device page. The first boot
of a machine can come from the firmware's one-time boot menu (F12 on Dell). Legacy-BIOS machines still need the
network first in their boot order.


```sh
cd server
python -m venv .venv && .venv/Scripts/activate      # or source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
uvicorn app.main:app --reload                       # uses SQLite in ./data by default
```

The agent (`agent/overlay/usr/local/bin/refurb-agent`) is plain Python 3 with no dependencies and can be run on any Linux box with
`refurb_server=... refurb_mode=inventory` in place of the kernel command line by editing the `OPTS` defaults.
