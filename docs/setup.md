# Server setup

## Hardware and network

* Any Linux box with Docker, 4 GB RAM, 50 GB disk (Windows ISO, driver packs, cached Alpine packages, certificates). A TrueNAS SCALE app, a Proxmox VM or a mini PC all work.
* A **fixed IP** on the same LAN/VLAN as the bench. Everything refers to it (`SERVER_IP`).
* The bench network must allow broadcast DHCP between the machines and the server (same L2 segment). Proxy-DHCP does not work across routers.
* Your existing router keeps handing out addresses; nothing changes there. If a firmware ignores proxy-DHCP (rare), set DHCP options 66 = `SERVER_IP` and 67 = `undionly.kpxe` (BIOS) / `snponly.efi` (UEFI) on the router instead and remove the `pxe` service.

## Install

```sh
git clone https://github.com/marcelpoth/refurb-suite.git refurb-suite && cd refurb-suite
cp .env.example .env && nano .env        # SERVER_IP, POSTGRES_PASSWORD, company name
docker compose up -d --build
docker compose logs -f api               # should end with "Application startup complete"
```

Open `http://SERVER_IP:8000`. Book in a test device with **New**.

## Boot files

Third-party boot files are not in the repo. Fetch them once (and again when you want a newer ShredOS):

```sh
docker run --rm -it -v "$PWD":/w -w /w/netboot/scripts alpine:3.21 sh -c \
  'apk add --no-cache curl jq p7zip unzip tar python3 >/dev/null && sh fetch-all.sh'
```

This downloads iPXE, the ShredOS kernel (extracted from the latest release ISO), the Alpine netboot kernel and
module image, Memtest86+, wimboot, and builds the agent overlay. Check `netboot/http/*` afterwards. If the ShredOS
extraction fails because the release layout changed, run `fetch-shredos.sh` by hand and look at the listed files; the
kernel is the single large file (typically `boot/shredos` or `shredos`).

Re-run `python3 agent/build-overlay.py` whenever you change `SERVER_IP` or anything under `agent/overlay/`.

## Ports

| Port | Service | Used by |
|------|---------|---------|
| 67/4011 UDP, 69 UDP | dnsmasq proxy-DHCP + TFTP (host network) | PXE firmware |
| 80 | nginx: iPXE menu, kernels, overlay, WinPE, Alpine package cache, `/api` proxy | iPXE, Alpine agent, ShredOS hook, audit script |
| 443 | nginx HTTPS → web app | your phone (camera scanning needs HTTPS) |
| 8000 | web app and API directly | bench, browser, WinPE |
| 445 | Samba `deploy` share: Windows ISO, driver packs | WinPE / Windows Setup |
| 21 + 21000-21010 | optional FTP drop for ShredOS `shredos_output` (profile `ftp`) | ShredOS |

## Phone app

Open `https://SERVER_IP` on the phone, accept the self-signed certificate once (or install `netboot/nginx/certs/refurb.crt`
as a trusted CA under Android settings → Security → Install certificate), then "Add to home screen". The **Scan** page
uses the camera to read labels. Set `BASE_URL=https://SERVER_IP` in `.env` so printed QR codes open over HTTPS.

## Labels

`/labels?lot=<lot>` or `/labels?tags=YL-00001,YL-00002` renders 50 × 25 mm labels with QR code, asset tag, model and
company. Print on label sheets or a label printer at 100 %. Bulk intake (**New**, count > 1) jumps straight to the label sheet.
The QR opens the device's public report (`PUBLIC_BASE_URL/r/<token>`, see README "Public report"); the portal's scanner
resolves it to the device page.

## Wipe certificates

Three ways in, all end up on the drive's row and the device page:

1. **Post-wipe hook (default)**. The iPXE menu passes `shredos_post_wipe="http://SERVER_IP/scripts/post-wipe.sh http://SERVER_IP:8000"`. After every wipe ShredOS downloads and runs the script, which uploads the nwipe log and PDF with the machine's system serial. Verify once with your ShredOS version: the script searches the usual output folders and logs to `/tmp/post-wipe.log` on the wiped machine.
2. **FTP drop**. Start `docker compose --profile ftp up -d` and add `shredos_output="ftp:SERVER_IP:/incoming:shredos:<FTP_PASSWORD>"` to the ShredOS kernel line (check the exact syntax in the ShredOS README for your release). Files land in `data/incoming` and are imported every 30 s.
3. **Manual**. Copy PDFs/logs from a USB stick into `data/incoming`, or upload them on the device page.

Drives are matched by serial number. Anything that does not match shows under **Wipes** with a Link button.

## Backups

Everything lives in the `pgdata` volume and `./data` (certificates, photos). `docker compose exec db pg_dump -U refurb refurb > backup.sql` plus a copy of `data/` is a complete backup.

## Updating

```sh
git pull && docker compose up -d --build
```
Database tables are created automatically; column additions in later versions ship with a migration note.
