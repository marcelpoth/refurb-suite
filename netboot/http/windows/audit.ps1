<#
  Runs in Windows audit mode after Setup (downloaded by the unattend RunSynchronous command).
  1. Windows Update until nothing is left (drivers included), surviving reboots via RunOnce
  2. Battery report, activation status (no branding: Windows stays vanilla)
  3. Report to the inventory server, blank product key / share credentials in Setup's cached answer files
  4. sysprep /oobe /shutdown so the customer gets a fresh out-of-box experience
  Every report to the server carries the tail of C:\Refurb\audit.log, and any unexpected error is reported as stage
  'audit_error' (sysprep trouble as 'seal_failed'), so the device page tells what happened without a trip to the machine.
  Served from netboot/http/windows/audit.ps1 (copy there from windows/audit/ after editing).
#>
param(
  [Parameter(Mandatory)] [string]$Server,
  [string]$AssetTag = '',          # empty: looked up on the server by this machine's BIOS serial number
  [int]$Round = 1
)
$ErrorActionPreference = 'Continue'
New-Item -ItemType Directory C:\Refurb -Force | Out-Null
$log = 'C:\Refurb\audit.log'
function Say($m) { $line = "$(Get-Date -Format s) $m"; Write-Host $line; Add-Content $log $line }
# One copy at a time. After an update reboot the script is started by RunOnce, and Windows may also run the answer file's
# audit command again, which would begin at round 1. Whoever comes second leaves, and the round is kept on disk.
$mutex = New-Object System.Threading.Mutex($false, 'Global\RefurbAudit')
$first = $true
try { $first = $mutex.WaitOne(0) } catch [System.Threading.AbandonedMutexException] { $first = $true }
if (-not $first) { Say "another copy of the audit script is already running, leaving"; exit 0 }
$roundFile = 'C:\Refurb\round.txt'
if (Test-Path $roundFile) { $Round = [Math]::Max($Round, [int](Get-Content $roundFile -TotalCount 1)) }
function LogTail { try { (Get-Content $log -Tail 80 -ErrorAction Stop) -join "`n" } catch { '' } }

if (-not $AssetTag) {
  $serial = (Get-CimInstance Win32_BIOS).SerialNumber.Trim()
  $url = "$Server/api/deploy/plan?serial=$([uri]::EscapeDataString($serial))&force=true"
  $plan = $null
  for ($i = 0; $i -lt 60 -and -not $plan; $i++) { try { $plan = Invoke-RestMethod $url -TimeoutSec 20 } catch { Start-Sleep 10 } }
  if (-not $plan) { Say "cannot reach $url, giving up"; exit 1 }
  $AssetTag = $plan.asset_tag
  Say "serial $serial is $AssetTag ($("$($plan.manufacturer) $($plan.product_name)".Trim()))"
}
function Post($stage, $details = @{}, $activation = $null) {
  $details['log'] = LogTail
  $body = @{ asset_tag = $AssetTag; stage = $stage; details = $details; activation = $activation; edition = (Get-CimInstance Win32_OperatingSystem).Caption } | ConvertTo-Json -Depth 6
  $err = $null
  for ($i = 0; $i -lt 10; $i++) {
    try { Invoke-RestMethod -Method Post -Uri "$Server/api/ingest/windows" -ContentType 'application/json' -Body $body -TimeoutSec 20 | Out-Null; return }
    catch { $err = $_; Start-Sleep 6 }
  }
  Say "could not report stage ${stage}: $err"
}
function ScheduleResume {
  # Double quotes only: with -File, powershell.exe hands single quotes to the script as part of the value and splits on
  # the spaces inside them, so the script never starts. Windows also limits a RunOnce command to 260 characters.
  Set-Content $roundFile ($Round + 1)
  $cmd = "powershell -NoProfile -ExecutionPolicy Bypass -File C:\Refurb\audit.ps1 -Server `"$Server`" -AssetTag `"$AssetTag`" -Round $($Round + 1)"
  Set-ItemProperty -Path 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\RunOnce' -Name 'RefurbAudit' -Value $cmd
}

Say "audit round $Round for $AssetTag (PowerShell $($PSVersionTable.PSVersion), build $((Get-CimInstance Win32_OperatingSystem).BuildNumber))"
if ($Round -eq 1) { Post 'audit_start' @{ round = 1 } }

try {
  # Close the sysprep window audit mode opens; we run sysprep ourselves at the end
  Get-Process sysprep -ErrorAction SilentlyContinue | Stop-Process -Force

  # Wait for internet. Plain http: that host serves no valid https certificate, and https here cost five minutes per run.
  $online = $false
  $deadline = (Get-Date).AddMinutes(5)
  while ((Get-Date) -lt $deadline) {
    try { Invoke-WebRequest 'http://www.msftconnecttest.com/connecttest.txt' -UseBasicParsing -TimeoutSec 5 | Out-Null; $online = $true; break } catch { Start-Sleep 5 }
  }
  Say "internet: $(if ($online) { 'reachable' } else { 'NOT reachable after 5 minutes (bench network without internet access?)' })"

  # No OEM/support branding: the customer gets a vanilla Windows (Settings > About shows only what the firmware says).

  # Windows Update via the agent COM API: software + drivers, loop until clean, reboot when required
  $installed = 0; $needReboot = $false; $wuError = $null; $titles = @()
  try {
    foreach ($svc in 'wuauserv', 'bits', 'cryptsvc') {
      try { Set-Service $svc -StartupType Manual -ErrorAction SilentlyContinue; Start-Service $svc -ErrorAction SilentlyContinue } catch {}
    }
    $session = New-Object -ComObject Microsoft.Update.Session
    $searcher = $session.CreateUpdateSearcher()
    $searcher.Online = $true
    for ($pass = 0; $pass -lt 3; $pass++) {
      Say "searching for updates (pass $pass)"
      $result = $searcher.Search("IsInstalled=0 and IsHidden=0 and (Type='Software' or Type='Driver')")
      Say "search result code $($result.ResultCode), $($result.Updates.Count) update(s)"
      if ($result.Updates.Count -eq 0) { Say "no more updates"; break }
      $coll = New-Object -ComObject Microsoft.Update.UpdateColl
      foreach ($u in $result.Updates) {
        if (-not $u.EulaAccepted) { $u.AcceptEula() }
        [void]$coll.Add($u); $titles += $u.Title; Say "  $($u.Title)"
      }
      $dl = $session.CreateUpdateDownloader(); $dl.Updates = $coll; $dr = $dl.Download()
      Say "download result $($dr.ResultCode)"
      $inst = $session.CreateUpdateInstaller(); $inst.Updates = $coll; $r = $inst.Install()
      Say "install result $($r.ResultCode) (2 = ok, 3 = ok with errors, 4 = failed), reboot required: $($r.RebootRequired)"
      if ($r.ResultCode -in 2, 3) { $installed += $coll.Count }
      if ($r.RebootRequired) { $needReboot = $true; break }
      if ($r.ResultCode -ge 4) { break }
    }
  } catch {
    $wuError = "$_ (HRESULT 0x{0:X8})" -f $_.Exception.HResult
    Say "Windows Update error: $wuError"
  }

  if ($needReboot -and $Round -lt 6) {
    Say "rebooting to continue updates (round $($Round + 1))"
    Post 'updates_reboot' @{ round = $Round; installed = $installed; titles = $titles }
    ScheduleResume
    Restart-Computer -Force
    exit
  }
  Post 'updates_done' @{ rounds = $Round; installed = $installed; titles = $titles; online = $online; error = $wuError }

  # Battery report and activation
  $battery = $null
  try {
    $hasBattery = [bool](Get-CimInstance Win32_Battery -ErrorAction SilentlyContinue)
    if ($hasBattery) {
      powercfg /batteryreport /xml /output C:\Refurb\battery.xml 2>&1 | Out-Null
      [xml]$b = Get-Content C:\Refurb\battery.xml -ErrorAction Stop
      $bat = $b.BatteryReport.Batteries.Battery | Select-Object -First 1
      if ($bat) { $battery = @{ design = [int]$bat.DesignCapacity; full = [int]$bat.FullChargeCapacity; cycles = [int]$bat.CycleCount; health = [math]::Round(100 * [int]$bat.FullChargeCapacity / [math]::Max(1, [int]$bat.DesignCapacity)) } }
    } else { Say "no battery (desktop)" }
  } catch { Say "battery report skipped: $_" }
  $activation = 'no product key'
  try {
    $lic = Get-CimInstance SoftwareLicensingProduct -Filter "ApplicationID='55c92734-d682-4d71-983e-d6ec3f16059f' and PartialProductKey is not null" -ErrorAction Stop | Select-Object -First 1
    if ($lic) {
      $activation = switch ([int]$lic.LicenseStatus) { 1 { 'Licensed' } 0 { 'Unlicensed' } 2 { 'OOB grace' } 3 { 'OOT grace' } 4 { 'Non-genuine grace' } 5 { 'Notification' } 6 { 'Extended grace' } default { "unknown ($($lic.LicenseStatus))" } }
    }
  } catch { Say "activation query failed: $_" }
  Say "activation: $activation"
  $drivers = @()
  try { $drivers = @(Get-CimInstance Win32_PnPEntity -ErrorAction Stop | Where-Object { $_.ConfigManagerErrorCode -ne 0 } | Select-Object -ExpandProperty Name) } catch {}
  if ($drivers.Count) { Say "devices with problems: $($drivers -join ', ')" }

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
  $sp = Start-Process "$env:SystemRoot\System32\Sysprep\sysprep.exe" -ArgumentList '/oobe', '/shutdown', '/quiet', '/unattend:C:\Refurb\oobe.xml' -PassThru
  # sysprep normally shuts the machine down from here. If we are still running after ten minutes, it failed.
  if (-not $sp.WaitForExit(600000)) { Say "sysprep still running after 10 minutes" } else { Say "sysprep exited with code $($sp.ExitCode)" }
  Start-Sleep 60
  $spLog = ''
  try { $spLog = (Get-Content "$env:SystemRoot\System32\Sysprep\Panther\setuperr.log" -Tail 40 -ErrorAction Stop) -join "`n" } catch {}
  Say "machine did not shut down after sysprep; sysprep errors: $spLog"
  Post 'seal_failed' @{ exit_code = $sp.ExitCode; sysprep_errors = $spLog }
} catch {
  $where = $_.InvocationInfo.ScriptLineNumber
  Say "FATAL at line ${where}: $_"
  Post 'audit_error' @{ error = "$_"; line = $where; round = $Round }
  exit 1
}
