# Things only you can do

Everything in this repository was written and syntax-checked, and the inventory server's test suite passes, but nothing
here has touched real hardware yet. These are the steps that need you, your network or Microsoft's downloads.

## Must do before first use

1. **Pick the server and give it a fixed IP.** Put that IP in `.env` as `SERVER_IP`. Docker must be installed on it.
2. **`docker compose up -d --build`** on the server, then run the fetch command from `docs/setup.md` to download iPXE,
   ShredOS, Alpine, Memtest86+ and wimboot.
3. **Turn off Secure Boot** on bench machines (one-time per machine, in firmware setup). Set SATA to AHCI where it says RAID/VMD.
4. **First real boot test.** Netboot one laptop, pick *Inventory*. Expect: Alpine downloads packages (slow the first time,
   cached after), prints the specs, the device appears in the web app, the machine powers off. If it stalls, read the screen
   and `docs/troubleshooting` notes at the end of this file.
5. **ShredOS hook verification.** Wipe one scrap drive with the interactive entry, then check **Wipes** in the web app. If no
   certificate arrived, look at `/tmp/post-wipe.log` on the machine (Alt+F2 for a console in ShredOS) to see which folder the
   PDF was written to, and add it to `netboot/http/scripts/post-wipe.sh`. Fallback: the FTP profile.

## For Windows installs

6. **Install the Windows ADK + WinPE add-on** on your Windows PC and run `windows/winpe/Build-WinPE.ps1` as Administrator.
   Copy the three output files to `netboot/http/winpe/` on the server.
7. **Download the Windows 11 ISO** from Microsoft and copy its contents into `netboot/smb/win11/`.
8. **Driver packs** for your common models into `netboot/smb/drivers/` (scripts in `windows/drivers/`).
9. **Licensing decision.** Firmware-key machines activate by themselves. For the rest, join Microsoft's Registered
   Refurbisher Program or buy keys another legitimate way, and enter keys on the device page (plan = purchased).
10. **Test on one machine** end to end. The audit script's log is `C:\Refurb\audit.log` on the target until first customer logon.

## For the wipe certificates

Fill in `COMPANY_ADDRESS`, `COMPANY_CONTACT`, `COMPANY_PHONE` and `OPERATOR_NAME` in `.env` (TrueNAS: re-render and
paste the YAML once, see docs/truenas.md "Updating"). ShredOS prints them under "Organisation Performing The Disk
Erasure" on every PDF; the customer block is left empty unless `REFURB_CUSTOMER_*` is set. Certificate times are
local (`TIMEZONE` / `POSIX_TZ`), set by the pre-wipe hook together with the clock, which ShredOS otherwise runs in UTC.

## For the shop link

11. In Medusa admin create a **secret API key** (Settings → API key management), put the backend URL and the key in `.env`
    as `MEDUSA_URL` and `MEDUSA_API_KEY`, restart (`docker compose up -d`). The *Create shop draft* button appears on device pages.
    Optionally set `MEDUSA_SALES_CHANNEL_ID` so drafts land in the right channel.

## Nice to have

12. **Label printer.** Labels are 50 × 25 mm HTML; any label printer that takes a browser print job works. Adjust the CSS in
    `server/app/templates/labels.html` for your stock.
13. **Phone certificate.** Install `netboot/nginx/certs/refurb.crt` on the Android phone so camera scanning works without warnings.
14. **Backups** of the `pgdata` volume and `data/` (see `docs/setup.md`).
15. **Public report for customers.** The label QR opens `/r/<token>`. To let a buyer's phone reach it, publish the
    portal's `/r/` and `/static/` paths only (reverse proxy, for example `report.yardlo.se` → `10.100.1.215:8000`, with
    `location /r/` and `location /static/` and nothing else: the portal has no login). Then set `PUBLIC_BASE_URL` in
    `.env` (TrueNAS: re-render the YAML) and reprint labels; old labels still open the device page on the bench.
16. **USB stick** for machines that will not PXE boot: `netboot/usb/Make-UsbStick.ps1 -Drive E: -ServerIp 10.100.1.215`.
17. **Fast erase on real drives.** The first time a plan runs after this change, check the device page after the
    *Fast erase* stage: its note lists each drive and what happened (`nvme0n1: NVMe Sanitize (block erase) in 3 min,
    sampled 66/66 blocks blank` or `sda: drive security is frozen by the firmware (left for ShredOS)`), and the
    certificate under Wipes holds the tool output. An interrupted ATA secure erase can leave the drive locked with
    password `refurb`: `hdparm --user-master u --security-disable refurb /dev/sdX` from the Alpine shell clears it.

## Known limits to be aware of

* ShredOS/nwipe does not do NVMe secure erase; it overwrites. The *Fast erase* stage (agent) covers that with NVMe
  Sanitize / Format and ATA Secure Erase; ShredOS remains the fallback for drives the command cannot handle. SATA
  drives are usually *frozen* by the firmware at boot, so on SATA machines expect the ShredOS overwrite unless you
  set `refurb_unfreeze=1` (suspend/resume trick) and your machines come back from suspend reliably.
* Windows 11 CPU capability detection in the agent is a heuristic (Intel ≥ 8th gen, AMD Ryzen ≥ 2000). Check odd CPUs by hand.
* Camera, microphone and the keyboard test in the functional kiosk rely on Chromium flags set by the agent; they will not
  work if you open the test page from a different browser over plain HTTP. Over HTTPS from the phone they do.
* The post-wipe hook and the `shredos_output` option are features of ShredOS that changed between releases; the scripts were
  written against the documented behaviour, not run against a specific build.
* Everything in `windows/` is written for the current ADK and Windows 11 24H2/25H2 media and was syntax-checked only.

## If a netboot stalls

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| Firmware says "no boot filename received" | Proxy-DHCP not seen | Server not on same L2 segment, or router filters DHCP; try router options 66/67 instead |
| iPXE loads, then "Could not boot: connection timed out" on a URL | nginx not reachable on port 80 | `docker compose ps`; firewall on the server host |
| ShredOS kernel loads for minutes | Still fetched over TFTP | Check the menu goes through `http://…`, not tftp |
| UEFI machine ignores network entry | Secure Boot on | Turn it off |
| `windows_updates_done` arrives after exactly 5 minutes with `installed: 0`, then nothing more | Before 2026-12-23 the internet check used https on a host with a bad certificate, so every run waited the full 5 minutes; the rest of the run is now reported (`audit_error` / `seal_failed` with the script log) | Pull; the script is fetched live. Read the *details* of the Windows steps on the device page; `online: false` means the bench network has no internet |
| Windows stays in audit mode, sysprep window waiting for a click, nothing from `audit_start` on in the portal | Launcher in the unattend ended after the download (`break` inside ForEach-Object) | Fixed in deploy.ps1 (fetched live by WinPE, no rebuild). To finish a machine already sitting there: admin PowerShell `C:\Refurb\audit.ps1 -Server http://SERVER_IP:8000` |
| Machine sits on the functional-test result screen and never reboots | Hand-off from browser to reboot stalled | Fixed in the agent: the kiosk is killed, the console comes back, and `reboot -f` follows after 45 s. Rebuild the overlay (`sh update.sh`) |
| Inventory shows no disk, ShredOS wipes nothing, yet the firmware boot list names an NVMe drive (seen on an OptiPlex 7070) | SATA operation "RAID On": on 8th–10th gen Intel the NVMe drive is remapped into the SATA controller and Linux cannot see it at all | Set SATA operation to AHCI in BIOS setup, then start the pipeline again. The agent now halts the plan at inventory with exactly this hint; a drive-less nwipe log no longer creates a wipe record, and the wipe stage halts when the inventory saw no disk |
| Refurb menu shows only "...", Boot from local disk, Reboot, Power off | The menu grew past 20 lines; iPXE scrolls in whole pages and the preselected "local" entry sat on page 2 | Fixed 2026-12-21: rarely used entries moved to a *More* submenu, the main menu stays under 20 lines (comment in `boot.ipxe.template`). PgUp shows the rest meanwhile |
| Pipeline reboot boots the old Windows from the disk instead of PXE (typically inventory → wipe) | Disk still bootable and ahead of the network in the boot order | Fixed in the agent: it arms a one-shot UEFI network boot (BootNext) before every pipeline reboot; the device page shows "next boot armed to Boot…". Rebuild the overlay (`sh update.sh`). If it says "no network entry", enable UEFI network boot in the firmware; legacy BIOS needs network first in the order |
| Menu shows but keyboard does nothing (mouse never works in iPXE) | Full iPXE build grabbed the USB controller | DHCP option 67 → `netboot.xyz-snp.efi`; or queue a pipeline in the portal, which skips the menu |
| Alpine: "no apkovl" or packages fail | Overlay not built / `SERVER_IP` changed | `python3 agent/build-overlay.py`, check `netboot/http/alpine/` |
| Windows Setup: "no drives" | VMD/RAID mode or missing WinPE storage driver | AHCI in firmware; add vendor WinPE pack and rebuild |
| UEFI: kernel and initrd load, then black screen or "VFS: Unable to mount root fs" | iPXE on UEFI hands *every* image in memory (chained scripts included) to Linux as initrd | Every menu entry runs `imgfree` first (fixed 2026-12-19); keep that if you write your own entries |
| UEFI: Alpine entries show nothing after "EFI stub: Measured initrd" | Alpine's console driver is a module; nothing is drawn until it loads | Normal for a few seconds; the "early console" entry under Tools shows the whole boot |
| `http://server:8088/` gives 403 | Files not world-readable (dataset preset) | `chmod -R a+rX netboot data`; on TrueNAS the init container does this on every start |
| Inventory shows no disks on a Dell/HP/Lenovo | Intel VMD ("RAID On") hides the NVMe | Agent now loads the vmd driver; if still empty, set SATA mode to AHCI/NVMe in the BIOS |
| Inventory says no TPM on a machine that has one | TPM driver not bound | Agent now falls back to the SMBIOS TPM record; re-run Inventory |
| One file gives 403 right after `git pull` while the rest works | git created it without world-read bits (only with a compose file from before 2026-12-19; the file server now runs as root and reads everything) | `sh update.sh` instead of a bare pull; or re-paste the rendered compose YAML once |
