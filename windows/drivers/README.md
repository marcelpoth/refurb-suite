# Driver packs

WinPE injects drivers from `netboot/smb/drivers/<Vendor>/<Model>` during Windows Setup, using the folder the
inventory API computes from the DMI data: the vendor's first word, then the product name with every
non-alphanumeric run replaced by `_`. Examples:

| Machine (DMI)                        | Folder                              |
|--------------------------------------|-------------------------------------|
| Dell Inc. / Latitude 7400            | `Dell/Latitude_7400`                |
| HP / HP EliteBook 840 G6             | `HP/HP_EliteBook_840_G6`            |
| LENOVO / 20L5CTO1WW (ThinkPad T480)  | `Lenovo/20L5` (4-char prefix match) |

Anything in `_generic` is used when no model folder matches. Windows Update fills in the rest during the audit pass,
so missing packs cost time, not a failed install.

* **Dell**: `Get-DellDriverPack.ps1 -Model "Latitude 7400"` (reads Dell's public DriverPackCatalog)
* **Lenovo**: `Get-LenovoDriverPack.ps1 -MachineType 20L5`
* **HP**: install the HP Client Management Script Library (`Install-Module HPCMSL`), then
  `Get-SoftpaqList -Platform <SysID> -Os Win11 -Category Driverpack` and
  `Get-Softpaq -Number spXXXXX -Extract -DestinationPath <share>\HP\HP_EliteBook_840_G6`.
  The SysID (e.g. 8549) is the DMI `sku` field, visible in the device's raw inventory data.

For WinPE itself (so it can see NVMe drives and the network card) put the vendor's **WinPE driver pack** in
`windows/winpe/drivers` before running `Build-WinPE.ps1`. Dell publishes a "WinPE 11 driver pack", HP the
"HP WinPE Driver Pack", Lenovo "WinPE 10/11 drivers" on its SCCM driver pages.
