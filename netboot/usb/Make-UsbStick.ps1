<#
.SYNOPSIS
  Put iPXE and an autoexec that chains to the Refurb Suite menu on a FAT32 USB stick (UEFI).
.EXAMPLE
  .\Make-UsbStick.ps1 -Drive E: -ServerIp 10.100.1.215
  .\Make-UsbStick.ps1 -Drive E: -ServerIp 10.100.1.215 -Ipxe ..\ipxe\ipxe.efi
.NOTES
  Format the stick as FAT32 first (Explorer, right-click, Format). The script only copies two files and
  never formats or partitions anything.
#>
param(
  [Parameter(Mandatory)] [string] $Drive,
  [Parameter(Mandatory)] [string] $ServerIp,
  [string] $Ipxe = "",
  [int] $Port = 8088
)
$ErrorActionPreference = "Stop"
$root = $Drive.TrimEnd('\') + '\'
if (-not (Test-Path $root)) { throw "$Drive is not a mounted drive" }
$fs = (Get-Volume -DriveLetter $Drive.TrimEnd(':', '\')).FileSystem
if ($fs -ne "FAT32") { throw "$Drive is $fs, not FAT32: format it as FAT32 first (UEFI firmware only reads FAT)" }
$efi = Join-Path $root "EFI\BOOT"
New-Item -ItemType Directory -Force -Path $efi | Out-Null
$target = Join-Path $efi "BOOTX64.EFI"
if ($Ipxe) {
  Copy-Item -Force $Ipxe $target
} else {
  Write-Host "downloading ipxe.efi from boot.ipxe.org ..."
  Invoke-WebRequest -Uri "https://boot.ipxe.org/ipxe.efi" -OutFile $target -UseBasicParsing
}
$autoexec = @"
#!ipxe
# Refurb Suite USB boot: get an address, then load the bench menu from the server.
:retry
dhcp || goto retry
chain --autofree http://$ServerIp`:$Port/boot.ipxe || goto failed
:failed
echo Could not load http://$ServerIp`:$Port/boot.ipxe - is the cable in and the server up?
sleep 5
goto retry
"@
# iPXE wants LF line endings and no BOM
[IO.File]::WriteAllText((Join-Path $root "autoexec.ipxe"), ($autoexec -replace "`r`n", "`n"), (New-Object Text.UTF8Encoding $false))
Write-Host ("done: {0} bytes of iPXE, menu http://{1}:{2}/boot.ipxe" -f (Get-Item $target).Length, $ServerIp, $Port)
