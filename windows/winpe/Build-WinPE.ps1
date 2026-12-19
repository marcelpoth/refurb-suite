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
  [string]$CopyTo = "",            # e.g. \\10.100.1.215\deploy\winpe : upload the result when done
  [int]$HttpPort = 80
)
$ErrorActionPreference = 'Stop'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) { throw "DISM needs an elevated prompt: right-click PowerShell, 'Run as administrator', then run this script again." }
$adk = "${env:ProgramFiles(x86)}\Windows Kits\10\Assessment and Deployment Kit"
$dandi = "$adk\Deployment Tools\DandISetEnv.bat"
if (-not (Test-Path $dandi)) { throw "Windows ADK Deployment Tools not found at $adk. Install the ADK and the WinPE add-on first." }

# Runs DISM and stops with its last lines on any failure (silent failures left a half-built image before).
function Invoke-Dism([string[]]$DismArgs) {
  $out = & Dism.exe @DismArgs 2>&1
  if ($LASTEXITCODE -ne 0) {
    $tail = ($out | Where-Object { "$_" -match '\S' } | Select-Object -Last 6) -join "`n"
    throw "DISM $($DismArgs[0]) failed (exit $LASTEXITCODE):`n$tail"
  }
}

$work = "$env:TEMP\refurb-winpe"
$mount = "$work\mount"
# A previous run that was interrupted leaves the image mounted; deleting that folder makes every later mount fail.
if (Test-Path $mount) { & Dism.exe /Unmount-Image /MountDir:$mount /Discard 2>&1 | Out-Null }
& Dism.exe /Cleanup-Mountpoints 2>&1 | Out-Null
if (Test-Path $work) { Remove-Item $work -Recurse -Force }
cmd /c "`"$dandi`" && copype amd64 `"$work`"" | Out-Null
$wim = "$work\media\sources\boot.wim"
if (-not (Test-Path $wim)) { throw "copype did not produce ${wim}: is the WinPE add-on installed?" }
Write-Host "Mounting $wim"
Invoke-Dism @("/Mount-Image", "/ImageFile:$wim", "/Index:1", "/MountDir:$mount")
if (-not (Test-Path "$mount\Windows\System32")) { throw "Mount reported success but $mount\Windows\System32 is missing." }
$pkgs = "$adk\Windows Preinstallation Environment\amd64\WinPE_OCs"
foreach ($p in 'WinPE-WMI','WinPE-NetFx','WinPE-Scripting','WinPE-PowerShell','WinPE-DismCmdlets','WinPE-StorageWMI','WinPE-EnhancedStorage','WinPE-SecureStartup') {
  Write-Host "Adding $p"
  Invoke-Dism @("/Image:$mount", "/Add-Package", "/PackagePath:$pkgs\${p}.cab")
  $lang = "$pkgs\en-us\${p}_en-us.cab"
  if (Test-Path $lang) { Invoke-Dism @("/Image:$mount", "/Add-Package", "/PackagePath:$lang") }
}
if (Test-Path $Drivers) {
  $infs = Get-ChildItem $Drivers -Recurse -Filter *.inf
  if ($infs) { Write-Host "Adding $($infs.Count) WinPE drivers"; Invoke-Dism @("/Image:$mount", "/Add-Driver", "/Driver:$Drivers", "/Recurse", "/ForceUnsigned") }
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
Invoke-Dism @("/Unmount-Image", "/MountDir:$mount", "/Commit")
New-Item -ItemType Directory $Output -Force | Out-Null
Copy-Item $wim "$Output\boot.wim" -Force
Copy-Item "$work\media\Boot\BCD" "$Output\BCD" -Force
Copy-Item "$work\media\Boot\boot.sdi" "$Output\boot.sdi" -Force
Get-ChildItem $Output | Format-Table Name, @{n='MB';e={[math]::Round($_.Length/1MB,1)}}
if ($CopyTo) {
  Write-Host "Uploading to $CopyTo"
  foreach ($f in 'boot.wim', 'BCD', 'boot.sdi') { Copy-Item "$Output\$f" (Join-Path $CopyTo $f) -Force }
  Write-Host "Done. The server serves the new image on the next boot." -ForegroundColor Green
} else {
  Write-Host "Done. Upload boot.wim, BCD and boot.sdi to \\<server>\deploy\winpe\ (or rerun with -CopyTo)." -ForegroundColor Green
}
