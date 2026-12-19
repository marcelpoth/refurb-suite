<#
.SYNOPSIS
  Builds the WinPE boot image used by the "Install Windows 11" netboot entry.
.DESCRIPTION
  Run as Administrator on a Windows PC with the Windows ADK and the WinPE add-on installed
  (https://learn.microsoft.com/windows-hardware/get-started/adk-install).
  Produces boot.wim, BCD and boot.sdi in the output folder; copy them to netboot/http/winpe on the server.
.PARAMETER ServerIp   LAN IP of the refurb server (same as SERVER_IP in .env)
.PARAMETER Output     Where to put the three files
.PARAMETER Drivers    Optional folder with WinPE driver packs (storage/network .inf) to inject
#>
param(
  [Parameter(Mandatory)] [string]$ServerIp,
  [string]$Output = "$PSScriptRoot\out",
  [string]$Drivers = "$PSScriptRoot\drivers",
  [string]$SmbUser = "deploy",
  [string]$SmbPassword = "deploy",
  [int]$HttpPort = 80
)
$ErrorActionPreference = 'Stop'
$adk = "${env:ProgramFiles(x86)}\Windows Kits\10\Assessment and Deployment Kit"
$dandi = "$adk\Deployment Tools\DandISetEnv.bat"
if (-not (Test-Path $dandi)) { throw "Windows ADK Deployment Tools not found at $adk. Install the ADK and the WinPE add-on first." }
$work = "$env:TEMP\refurb-winpe"
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
cmd /c "`"$dandi`" && copype amd64 `"$work`"" | Out-Null
$mount = "$work\mount"
$wim = "$work\media\sources\boot.wim"
Write-Host "Mounting $wim"
Dism /Mount-Image /ImageFile:$wim /Index:1 /MountDir:$mount | Out-Null
$pkgs = "$adk\Windows Preinstallation Environment\amd64\WinPE_OCs"
foreach ($p in 'WinPE-WMI','WinPE-NetFx','WinPE-Scripting','WinPE-PowerShell','WinPE-DismCmdlets','WinPE-StorageWMI','WinPE-EnhancedStorage','WinPE-SecureStartup') {
  Write-Host "Adding $p"
  Dism /Image:$mount /Add-Package /PackagePath:"$pkgs\$p.cab" | Out-Null
  $lang = "$pkgs\en-us\${p}_en-us.cab"
  if (Test-Path $lang) { Dism /Image:$mount /Add-Package /PackagePath:$lang | Out-Null }
}
if (Test-Path $Drivers) {
  $infs = Get-ChildItem $Drivers -Recurse -Filter *.inf
  if ($infs) { Write-Host "Adding $($infs.Count) WinPE drivers"; Dism /Image:$mount /Add-Driver /Driver:$Drivers /Recurse /ForceUnsigned | Out-Null }
}
Write-Host "Copying deploy scripts"
New-Item -ItemType Directory "$mount\Deploy" -Force | Out-Null
Copy-Item "$PSScriptRoot\..\..\netboot\http\windows\deploy.ps1" "$mount\Deploy\deploy.ps1"
Copy-Item "$PSScriptRoot\..\..\netboot\http\windows\autounattend.template.xml" "$mount\Deploy\autounattend.template.xml"
@{ server_ip = $ServerIp; http_port = $HttpPort; api = "http://$ServerIp`:8000"; share = "\\$ServerIp\deploy"; smb_user = $SmbUser; smb_password = $SmbPassword } |
  ConvertTo-Json | Set-Content "$mount\Deploy\config.json" -Encoding ASCII
@"
wpeinit
wpeutil DisableFirewall
reg add HKLM\SYSTEM\CurrentControlSet\Services\LanmanWorkstation\Parameters /v AllowInsecureGuestAuth /t REG_DWORD /d 1 /f >nul
powershell -NoProfile -ExecutionPolicy Bypass -File X:\Deploy\deploy.ps1
"@ | Set-Content "$mount\Windows\System32\startnet.cmd" -Encoding ASCII
Write-Host "Committing"
Dism /Unmount-Image /MountDir:$mount /Commit | Out-Null
New-Item -ItemType Directory $Output -Force | Out-Null
Copy-Item $wim "$Output\boot.wim" -Force
Copy-Item "$work\media\Boot\BCD" "$Output\BCD" -Force
Copy-Item "$work\media\Boot\boot.sdi" "$Output\boot.sdi" -Force
Write-Host "Done. Copy these to the server's netboot/http/winpe/ folder:" -ForegroundColor Green
Get-ChildItem $Output | Format-Table Name, @{n='MB';e={[math]::Round($_.Length/1MB,1)}}
