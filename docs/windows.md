# Windows 11 deployment

**Boot order can stay "network first".** Once WinPE has started Windows Setup, the server answers every later network
boot of that machine with "boot from local disk" (no menu, no 20 s wait) until the audit script reports the machine
sealed or Setup reports a failure, or six hours have passed. The pipeline's Windows stage is marked done at that same
moment, so Setup's reboots can never land in WinPE again.

Before sealing, the audit script blanks the product key, share user name, password and UNC driver paths in every
answer file Windows Setup cached under `C:\Windows\Panther`, and C:\Refurb is removed at the customer's first logon,
so nothing from the bench network stays on a delivered machine.

## How it works

1. iPXE loads WinPE over HTTP with wimboot (`boot.wim`, `BCD`, `boot.sdi` from the share's `winpe/` folder, wimboot from `netboot/http/winpe`).
2. `deploy.ps1` in WinPE reads the BIOS serial, asks the API `GET /api/deploy/plan?serial=…` and gets back: asset tag, plan
   (`oem` / `purchased`), edition, product key (only for purchased), driver folder, locale, time zone, and whether to proceed.
   The API refuses when the device is untested, failed a test, or is not Windows 11 capable. The operator can type `FORCE`.
3. It maps `\\SERVER_IP\deploy`, picks the largest internal disk, chooses a UEFI (GPT) or BIOS (MBR) layout, fills in
   `autounattend.template.xml` and runs `W:\win11\setup.exe /unattend:…` from the share.
   Both `deploy.ps1` and the template live in `netboot/http/windows/` and WinPE downloads the current copies from the
   server at every boot, so changing them never needs a WinPE rebuild. Rebuild `boot.wim` only when `Build-WinPE.ps1`
   itself, the server IP or the SMB password changes. The Setup UI language is taken from the media's `sources\lang.ini`
   (your locale if the media has it, else the media's first language): a Swedish-only ISO installs in Swedish without
   stopping at the language page.
4. Setup installs, injects the model's driver pack, names the PC after the asset tag, and reboots into **audit mode**.
5. In audit mode the unattend runs one command: download `http://SERVER_IP:HTTP_PORT/windows/audit.ps1` and run it. The script
   installs every Windows Update (software and drivers, rebooting via RunOnce as needed), leaves Windows unbranded
   (no OEM or support details), collects the battery report and activation state, posts `sealed` to the API, and runs
   `sysprep /oobe /shutdown`. The device becomes `os_installed`.
6. The customer powers on into the normal Windows first-run experience with Swedish locale preselected.

## Licensing

* **Firmware key (plan `oem`)**: machines sold with Windows 8 or newer have the key in the ACPI MSDM table. The Alpine agent
  reads it and the device gets `oem_key_present`. Setup picks the matching edition and Windows activates online by itself.
  Leave *Windows edition* on "auto" unless Setup stops at an edition prompt; then set Home or Pro explicitly.
* **No firmware key, or you want Pro on a Home machine (plan `purchased`)**: enter the key on the device page. It is put in
  the unattend file in WinPE's RAM disk only, never on the share. Microsoft's Registered Refurbisher Program sells
  refurbisher licenses for exactly this case.
* The audit script reports `Licensed` / `Notification` etc. per device so you can see what still needs a key before it ships.

Not legal advice: check the current Microsoft refurbisher terms for Sweden before relying on the firmware-key route commercially.

## One-time preparation (on your Windows PC)

1. Install the **Windows ADK** and the **WinPE add-on** (same version) from Microsoft.
2. Optional but recommended: download the vendors' WinPE driver packs (Dell "WinPE 11", HP "WinPE Driver Pack", Lenovo "WinPE drivers")
   and extract them into `windows/winpe/drivers`. Without them WinPE may not see some NVMe drives or NICs.
3. Run as Administrator:
   ```powershell
   cd windows\winpe
   .\Build-WinPE.ps1 -ServerIp 192.168.1.10 -SmbPassword <SMB_PASSWORD from .env> -HttpPort <HTTP_PORT from .env>
   ```
   Upload `out\boot.wim`, `out\BCD`, `out\boot.sdi` to the share: `\\<server>\deploy\winpe\` (or pass
   `-CopyTo \\<server>\deploy\winpe` to the build script). The file server serves that folder directly, so the next
   boot uses the new image: no restart, no copying on the server. Files in the repo's `netboot/http/winpe/` are
   only used for what is not on the share (wimboot).
4. Download the Windows 11 ISO (Swedish or English, multi-edition) from Microsoft, mount it, and copy its **contents** to the
   server's `netboot/smb/win11/` so that `netboot/smb/win11/setup.exe` exists. If `sources\install.esd` is larger than 4 GB that is fine on SMB.
5. Driver packs: see `windows/drivers/README.md`. Start with the five models you see most.
6. Copy `windows/audit/audit.ps1` to `netboot/http/windows/audit.ps1` after any edit (the repo ships them identical).

## Operator notes

* Bench machines need Secure Boot **off** to netboot (iPXE and the Linux agent are unsigned). The unattend sets the
  `BypassSecureBootCheck` flag so Setup still runs; the customer can turn Secure Boot back on, and you may want to do so as
  the last step before boxing. TPM and CPU requirements are not bypassed.
* Intel VMD / RAID mode hides NVMe drives from WinPE and from ShredOS alike. Set SATA operation to AHCI in firmware.
* A machine that was never booted with the Inventory entry gets a prompt for its asset tag in WinPE.
* Hostname: `*`, so Windows generates its usual `DESKTOP-XXXXXXX`. The asset tag is not written anywhere on the machine; the audit script finds the record by BIOS serial.
* The whole install incl. updates takes 25–60 minutes depending on disk and internet; nothing needs attention after pressing the menu entry.
* **The bench network needs internet access** for Windows Update and activation. Without it the audit script reports
  `updates_done` with `online: false`, installs nothing and still seals the machine.
* Every Windows stage on the device page carries the tail of `C:\Refurb\audit.log` under *details*. An exception in the
  audit script shows as a failed `windows_audit_error` step with the line number; a sysprep that does not shut the
  machine down shows as `windows_seal_failed` with sysprep's error log. Both leave the machine at the audit-mode desktop.
* Machines that fail Windows 11 requirements show *not capable* on the device page. Set their plan to `linux` and
  use the Alpine shell entry or a Linux Mint ISO via Ventoy for now; a Linux install menu entry is the natural next addition.

## Why the audit step is started the way it is

Windows refuses an unattend file whose RunSynchronous `Path` is longer than 259 characters ("could not parse or process
the unattend answer file for pass [auditUser]"). The command in the auditUser pass therefore only downloads `audit.ps1`
from the file server and starts it with the API address; the script reads the machine's BIOS serial, asks
`/api/deploy/plan?serial=` for its asset tag, and takes it from there. The installed Windows gets no OEM or
support branding; it is left vanilla for the customer.
