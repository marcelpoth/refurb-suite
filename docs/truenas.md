# Running on TrueNAS SCALE

Written against your box: TrueNAS 25.10, pool `storage`, apps under `/mnt/storage/appdata`, SMB service on, and the
**netboot.xyz** app already running with host networking (it owns TFTP port 69 and your router most likely points
PXE clients at it already). That changes two things compared with a plain Docker host:

* **Keep netboot.xyz as the PXE entry point** and chain to the Refurb menu from it. No DHCP changes, no port fight.
  The dnsmasq service in this project is not needed and is left out of the rendered YAML.
* **Use TrueNAS's own SMB** for the Windows deploy share instead of a Samba container.

The TrueNAS web UI uses ports 80/443, so the Refurb HTTP server runs on **8088** and HTTPS on **8443**.

## 1. Datasets and files

Two datasets exist (created through the TrueNAS connector on 2026-12-19):

| Dataset | Mountpoint | Holds |
|---------|------------|-------|
| `storage/appdata/refurb` | `/mnt/storage/appdata/refurb` | this repository, the database files, certificates, photos, boot files |
| `storage/appdata/refurb-deploy` | `/mnt/storage/appdata/refurb-deploy` | the SMB share `deploy`: `win11/` (extracted ISO), `drivers/` and `winpe/` (boot.wim, BCD, boot.sdi from Build-WinPE) |

From the TrueNAS shell (System → Shell, or SSH as an admin user):

```sh
cd /mnt/storage/appdata/refurb
git clone https://github.com/marcelpoth/refurb-suite.git .   # private repo: use a GitHub token or SSH key on the TrueNAS box
cp .env.example .env
nano .env                          # SERVER_IP = the TrueNAS LAN IP, HTTP_PORT=8088, HTTPS_PORT=8443, POSTGRES_PASSWORD
mkdir -p data netboot/nginx/certs /mnt/storage/appdata/refurb-deploy/win11 /mnt/storage/appdata/refurb-deploy/drivers
```

Fetch the boot files and build the agent overlay (uses Docker, which TrueNAS has):

```sh
docker run --rm -it -v "$PWD":/w -w /w/netboot/scripts alpine:3.21 sh -c \
  'apk add --no-cache curl jq p7zip unzip tar python3 >/dev/null && sh fetch-all.sh'
```

## 2. Install the app

Render the compose file with your values and the absolute paths TrueNAS needs:

```sh
python3 netboot/scripts/render-compose.py > refurb-truenas.yml
cat refurb-truenas.yml
```

In the UI: **Apps → Discover Apps → ⋮ (top right) → Install via YAML**. Name `refurb`, paste the file, Save.
After a minute **Apps → refurb** shows four containers running (db, api, init exited 0, http).
The first start of `api` installs its Python packages into `data/pydeps` (30–60 s); later starts are instant.

Open `http://<TrueNAS IP>:8000`. Phone: `https://<TrueNAS IP>:8443`. `http://<TrueNAS IP>:8088/` must show a file listing;
a **403** there means the boot files are not world-readable (dataset preset): run
`sudo chmod -R a+rX /mnt/storage/appdata/refurb/netboot /mnt/storage/appdata/refurb/data` once, the init container keeps it that way afterwards.

Set `BASE_URL=https://<TrueNAS IP>:8443` in `.env` and re-render + re-install the app if you want QR labels to open over HTTPS.

## 3. Hook the menu into netboot.xyz

Open the netboot.xyz config UI (`http://<TrueNAS IP>:31010`) and edit the local main menu `menu.ipxe`:

```
item refurb ${space} Refurb bench (wipe, inventory, test, install)
```
in the item list, and at the end:
```
:refurb
chain http://<TrueNAS IP>:8088/boot.ipxe || goto menu
```

Save. Every machine that PXE-boots now sees "Refurb bench" in the netboot.xyz menu and lands in the Refurb menu.
If you would rather skip netboot.xyz's menu entirely, set netboot.xyz's `boot.cfg` to chain to the same URL as its
default, or make `refurb` the default item with `choose --default refurb --timeout 5000`.

Why the ShredOS entry inside netboot.xyz did not work for you: it downloads the ~100 MB kernel from GitHub on every boot
and has had BIOS-mode trouble. The Refurb menu serves it from the TrueNAS disk over the LAN.

**Keyboard dead in the netboot.xyz / Refurb menu (seen on an OptiPlex 7060)**: the default boot file
`netboot.xyz.efi` is the full iPXE build with its own USB host-controller drivers. On some firmware it takes the xHCI
controller away from the UEFI keyboard driver, and iPXE's tiny built-in keyboard driver does not cope with hubs or
wireless receivers. Point DHCP option 67 for UEFI clients at **`netboot.xyz-snp.efi`** instead (or
`netboot.xyz-snponly.efi`). Those builds carry no native drivers at all; they use the firmware's network stack and never
touch USB. Everything after that (Refurb menu, Alpine, ShredOS, WinPE) is chained over HTTP and does not care which
iPXE binary started it. Both files are served from the same netboot.xyz TFTP root as `netboot.xyz.efi`. Fallback if a
NIC then downloads very slowly or gets no address: that firmware's SNP driver is poor; go back to `netboot.xyz.efi`
for that model and use the portal's pipeline (queued stages need no keypress).

**Alternative without netboot.xyz**: stop the netboot.xyz app, set `PXE_MODE=dnsmasq` in `.env`, re-render, and
remove the PXE options (66/67) from your router. The proxy-DHCP service then answers on its own.

## 4. SMB share for Windows Setup

The share `deploy` → `/mnt/storage/appdata/refurb-deploy` exists (created through the connector). Two things the
connector cannot do, so they are yours:

1. **Credentials → Users → Add**: user `deploy`, password = `SMB_PASSWORD` from `.env`, no home directory, "SMB user" ticked.
2. **Datasets → refurb-deploy → Edit permissions**: give `deploy` read access (read-only is enough for WinPE; give your own
   user write access so you can copy files in from Windows).

Copy the Windows 11 ISO contents into `\\<TrueNAS IP>\deploy\win11\` (so `win11\setup.exe` exists) and driver packs into
`\\<TrueNAS IP>\deploy\drivers\<Vendor>\<Model>\` (see `windows/drivers/README.md`; pass `-Share \\<TrueNAS IP>\deploy\drivers`
to the download scripts).

The WinPE image built with `Build-WinPE.ps1 -ServerIp <TrueNAS IP> -SmbPassword <SMB_PASSWORD> -HttpPort 8088`
maps `\\<TrueNAS IP>\deploy` with that user.

## 5. Optional FTP drop for ShredOS

TrueNAS has an FTP service (System → Services → FTP). If you use `shredos_output=ftp:…` instead of the post-wipe hook,
point it at a local user whose home is `/mnt/storage/appdata/refurb/data/incoming`; the API imports from there every 30 s.

## Updating

```sh
cd /mnt/storage/appdata/refurb && sh update.sh
```
`update.sh` pulls, rebuilds the Alpine overlay and makes the served files world-readable again. The last step matters:
git writes new files with the shell's umask, and until they are readable by everyone the nginx worker answers 403
for exactly those files (the boot menu or the ShredOS hook, for example) while everything else still works.

Menu, overlay and hook changes are live at once. Code under `server/` is bind-mounted but the running process must
restart to load it: **Apps → refurb-suite → Stop, Start** (or `sh update.sh --restart` on the TrueNAS shell). Only when
`docker-compose.truenas.yml` itself changed do you re-render and paste the YAML again:

```sh
python3 netboot/scripts/render-compose.py > refurb-truenas.yml
```
then **Apps → refurb-suite → Edit**, paste, Save.

## Backups

Snapshot `storage/appdata/refurb` (and `refurb-deploy` if you care about the ISO and driver packs) with a periodic snapshot task: it holds the database files, certificates, photos and
the boot files. Replicate it with the rest of `appdata` to the `Test` pool as you already do.
