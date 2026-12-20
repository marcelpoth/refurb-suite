<#
  Runs in Windows audit mode after Setup (downloaded by the unattend RunSynchronous command).
  1. Windows Update until nothing is left (drivers included), surviving reboots via RunOnce
  2. Battery report, activation status (no branding: Windows stays vanilla)
  3. Report to the inventory server, blank product key / share credentials in Setup's cached answer files
  4. sysprep /oobe /shutdown so the customer gets a fresh out-of-box experience
  Served from netboot/http/windows/audit.ps1 (copy there from windows/audit/ after editing).
#>
param(
  [Parameter(Mandatory)] [string]$Server,
  [string]$AssetTag = '',          # empty: looked up on the server by this machine's BIOS serial number
  [string]$Company = 'Refurbished',
  [string]$SupportUrl = '',
  [string]$Model = '',
  [int]$Round = 1
)
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory C:\Refurb -Force | Out-Null
$log = 'C:\Refurb\audit.log'
function Say($m) { $line = "$(Get-Date -Format s) $m"; Write-Host $line; Add-Content $log $line }

if (-not $AssetTag) {
  $serial = (Get-CimInstance Win32_BIOS).SerialNumber.Trim()
  $url = "$Server/api/deploy/plan?serial=$([uri]::EscapeDataString($serial))&force=true"
  $plan = $null
  for ($i = 0; $i -lt 60 -and -not $plan; $i++) { try { $plan = Invoke-RestMethod $url -TimeoutSec 20 } catch { Start-Sleep 10 } }
  if (-not $plan) { Say "cannot reach $url, giving up"; exit 1 }
  $AssetTag = $plan.asset_tag; $Company = $plan.company_name; $SupportUrl = $plan.support_url
  $Model = ("$($plan.manufacturer) $($plan.product_name)").Trim()
  Say "serial $serial is $AssetTag ($Model)"
}
function Post($stage, $details = @{}, $activation = $null) {
  $body = @{ asset_tag = $AssetTag; stage = $stage; details = $details; activation = $activation; edition = (Get-CimInstance Win32_OperatingSystem).Caption } | ConvertTo-Json -Depth 6
  for ($i = 0; $i -lt 10; $i++) { try { Invoke-RestMethod -Method Post -Uri "$Server/api/ingest/windows" -ContentType 'application/json' -Body $body -TimeoutSec 20 | Out-Null; return } catch { Start-Sleep 6 } }
  Say "could not report stage $stage"
}
function ScheduleResume {
  $cmd = "powershell -NoProfile -ExecutionPolicy Bypass -File C:\Refurb\audit.ps1 -Server '$Server' -AssetTag '$AssetTag' -Company '$Company' -SupportUrl '$SupportUrl' -Model '$Model' -Round $($Round + 1)"
  Set-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce' -Name 'RefurbAudit' -Value $cmd
}

New-Item -ItemType Directory C:\Refurb -Force | Out-Null
Say "audit round $Round for $AssetTag"
if ($Round -eq 1) { Post 'audit_start' @{ round = 1 } }

# Close the sysprep window audit mode opens; we run sysprep ourselves at the end
Get-Process sysprep -ErrorAction SilentlyContinue | Stop-Process -Force

# Wait for internet
$deadline = (Get-Date).AddMinutes(5)
while ((Get-Date) -lt $deadline) { try { Invoke-WebRequest 'https://www.msftconnecttest.com/connecttest.txt' -UseBasicParsing -TimeoutSec 5 | Out-Null; break } catch { Start-Sleep 5 } }

# No OEM/support branding: the customer gets a vanilla Windows (Settings > About shows only what the firmware says).

# Windows Update via the agent COM API: software + drivers, loop until clean, reboot when required
$installed = 0; $needReboot = $false
try {
  $session = New-Object -ComObject Microsoft.Update.Session
  $searcher = $session.CreateUpdateSearcher()
  for ($pass = 0; $pass -lt 3; $pass++) {
    Say "searching for updates (pass $pass)"
    $result = $searcher.Search("IsInstalled=0 and IsHidden=0 and (Type='Software' or Type='Driver')")
    if ($result.Updates.Count -eq 0) { Say "no more updates"; break }
    $coll = New-Object -ComObject Microsoft.Update.UpdateColl
    foreach ($u in $result.Updates) { if (-not $u.EulaAccepted) { $u.AcceptEula() }; [void]$coll.Add($u); Say "  $($u.Title)" }
    $dl = $session.CreateUpdateDownloader(); $dl.Updates = $coll; [void]$dl.Download()
    $inst = $session.CreateUpdateInstaller(); $inst.Updates = $coll; $r = $inst.Install()
    $installed += $coll.Count
    Say "install result $($r.ResultCode), reboot required: $($r.RebootRequired)"
    if ($r.RebootRequired) { $needReboot = $true; break }
  }
} catch { Say "Windows Update error: $_" }

if ($needReboot -and $Round -lt 6) {
  Say "rebooting to continue updates (round $($Round + 1))"
  Post 'updates_reboot' @{ round = $Round; installed = $installed }
  ScheduleResume
  Restart-Computer -Force
  exit
}
Post 'updates_done' @{ rounds = $Round; installed = $installed }

# Battery report and activation
$battery = $null
try {
  powercfg /batteryreport /xml /output C:\Refurb\battery.xml | Out-Null
  [xml]$b = Get-Content C:\Refurb\battery.xml
  $bat = $b.BatteryReport.Batteries.Battery | Select-Object -First 1
  if ($bat) { $battery = @{ design = [int]$bat.DesignCapacity; full = [int]$bat.FullChargeCapacity; cycles = [int]$bat.CycleCount; health = [math]::Round(100 * [int]$bat.FullChargeCapacity / [math]::Max(1, [int]$bat.DesignCapacity)) } }
} catch {}
$lic = Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationID='55c92734-d682-4d71-983e-d6ec3f16059f' and PartialProductKey is not null" | Select-Object -First 1
$activation = 'no product key'
if ($lic) {
  $activation = switch ($lic.LicenseStatus) { 1 { 'Licensed' } 0 { 'Unlicensed' } 2 { 'OOB grace' } 3 { 'OOT grace' } 4 { 'Non-genuine grace' } 5 { 'Notification' } 6 { 'Extended grace' } default { "unknown ($($lic.LicenseStatus))" } }
}
Say "activation: $activation"
$drivers = Get-CimInstance Win32_PnPEntity | Where-Object { $_.ConfigManagerErrorCode -ne 0 } | Select-Object -ExpandProperty Name
if ($drivers) { Say "devices with problems: $($drivers -join ', ')" }

# OOBE unattend for the customer: locale only, everything else is Microsoft's normal first-run experience
$locale = (Get-WinSystemLocale).Name
@"
<?xml version="1.0" encoding="utf-8"?>
<unattend xmlns="urn:schemas-microsoft-com:unattend">
  <settings pass="oobeSystem">
    <component name="Microsoft-Windows-International-Core" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS">
      <InputLocale>$locale</InputLocale><SystemLocale>$locale</SystemLocale><UILanguage>en-US</UILanguage><UserLocale>$locale</UserLocale>
    </component>
    <component name="Microsoft-Windows-Shell-Setup" processorArchitecture="amd64" publicKeyToken="31bf3856ad364e35" language="neutral" versionScope="nonSxS" xmlns:wcm="http://schemas.microsoft.com/WMIConfig/2002/State">
      <OOBE><ProtectYourPC>1</ProtectYourPC></OOBE>
      <FirstLogonCommands>
        <SynchronousCommand wcm:action="add"><Order>1</Order><CommandLine>cmd /c rmdir /s /q C:\Refurb</CommandLine><RequiresUserInput>false</RequiresUserInput></SynchronousCommand>
      </FirstLogonCommands>
    </component>
  </settings>
</unattend>
"@ | Set-Content C:\Refurb\oobe.xml -Encoding UTF8

Remove-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce' -Name 'RefurbAudit' -ErrorAction SilentlyContinue

# Windows Setup keeps copies of the install answer file under C:\Windows\Panther. Ours carried the product key and,
# when a driver folder was used, the deploy share's user name and password. Setup is documented to blank most of
# that itself, but this machine leaves the building, so blank every secret-bearing element in every cached copy.
$scrubbed = @()
$candidates = @("$env:SystemRoot\Panther\unattend.xml", "$env:SystemRoot\Panther\Unattend\unattend.xml", "$env:SystemRoot\System32\Sysprep\unattend.xml") +
  @(Get-ChildItem "$env:SystemRoot\Panther" -Recurse -Include '*unattend*.xml' -ErrorAction SilentlyContinue | Select-Object -ExpandProperty FullName)
foreach ($f in ($candidates | Sort-Object -Unique)) {
  if (-not (Test-Path $f)) { continue }
  try {
    $x = Get-Content $f -Raw
    $y = $x -replace '<Password>[^<]*</Password>', '<Password>*</Password>' -replace '<Username>[^<]*</Username>', '<Username>*</Username>' `
            -replace '<Domain>[^<]*</Domain>', '<Domain>*</Domain>' -replace '<Key>[^<]*</Key>', '<Key>*</Key>' `
            -replace '<Path>\\\\[^<]*</Path>', '<Path>*</Path>'
    if ($y -ne $x) { Set-Content $f $y -Encoding UTF8; $scrubbed += $f }
  } catch { Say "could not scrub $f : $_" }
}
Say "scrubbed cached answer files: $($scrubbed -join ', ')"

Post 'sealed' @{ updates_installed = $installed; rounds = $Round; battery = $battery; problem_devices = $drivers; scrubbed = $scrubbed; edition = (Get-CimInstance Win32_OperatingSystem).Caption; build = (Get-CimInstance Win32_OperatingSystem).BuildNumber } $activation
Say "sealing with sysprep /oobe /shutdown"
Start-Sleep 5
& "$env:SystemRoot\System32\Sysprep\sysprep.exe" /oobe /shutdown /quiet /unattend:C:\Refurb\oobe.xml
