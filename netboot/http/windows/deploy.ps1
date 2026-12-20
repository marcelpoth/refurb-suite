# Runs inside WinPE (started by startnet.cmd). Asks the inventory server what to do with this machine,
# then launches Windows Setup unattended from the SMB share with drivers for this model.
$ErrorActionPreference = 'Continue'
$cfg = Get-Content X:\Deploy\config.json | ConvertFrom-Json
function Say($m, $c = 'Cyan') { Write-Host "[refurb] $m" -ForegroundColor $c }
function Post($path, $body) { try { Invoke-RestMethod -Method Post -Uri "$($cfg.api)$path" -ContentType 'application/json' -Body ($body | ConvertTo-Json -Depth 5) -TimeoutSec 20 | Out-Null } catch { Say "POST $path failed: $_" Yellow } }
function Coalesce($a, $b) { if ($null -ne $a -and "$a" -ne '') { $a } else { $b } }

Say "Waiting for network..."
$serial = (Get-CimInstance Win32_BIOS).SerialNumber.Trim()
$deadline = (Get-Date).AddMinutes(3)
$health = $null
do { try { $health = Invoke-RestMethod "$($cfg.api)/api/health" -TimeoutSec 5 } catch { Start-Sleep 3 } } while (-not $health -and (Get-Date) -lt $deadline)
if (-not $health) { Say "Server $($cfg.api) not reachable. Check cable/DHCP. Dropping to a prompt." Red; cmd /k; exit }

# Use the newest deploy script and unattend template from the server, so boot.wim never needs a rebuild for them.
if (-not $env:REFURB_LIVE) {
  $base = "http://$($cfg.server_ip):$($cfg.http_port)/windows"
  try {
    Invoke-WebRequest "$base/deploy.ps1" -OutFile X:\Deploy\deploy.live.ps1 -UseBasicParsing -TimeoutSec 15
    Invoke-WebRequest "$base/autounattend.template.xml" -OutFile X:\Deploy\autounattend.template.xml -UseBasicParsing -TimeoutSec 15
    Say "Running the deploy script served by $base"
    $env:REFURB_LIVE = '1'
    powershell -NoProfile -ExecutionPolicy Bypass -File X:\Deploy\deploy.live.ps1
    exit
  } catch { Say "Could not fetch $base/deploy.ps1 ($_); using the copy built into WinPE." Yellow }
}

Say "Asking for deployment plan for serial $serial"
$plan = $null
try { $plan = Invoke-RestMethod "$($cfg.api)/api/deploy/plan?serial=$([uri]::EscapeDataString($serial))" } catch {
  if ($_.Exception.Response.StatusCode.value__ -eq 404) {
    Say "This machine is not in the inventory. Boot the Inventory entry first, or type an asset tag." Yellow
    $tag = Read-Host "Asset tag (blank to abort)"
    if ($tag) { try { $plan = Invoke-RestMethod "$($cfg.api)/api/deploy/plan?asset_tag=$tag&serial=$([uri]::EscapeDataString($serial))" } catch { Say "$_" Red } }
  } else { Say "$_" Red }
}
if (-not $plan) { Say "No plan. Press any key to reboot."; [void][Console]::ReadKey(); wpeutil reboot; exit }
Say ("Plan for {0}: {1} / edition {2} / drivers {3} / proceed {4} {5}" -f $plan.asset_tag, $plan.plan, (Coalesce $plan.edition 'auto from firmware key'), $plan.driver_folder, $plan.proceed, $plan.reason)
if (-not $plan.proceed) {
  $a = Read-Host "Server says do not proceed. Type FORCE to install anyway, anything else to reboot"
  if ($a -ne 'FORCE') { wpeutil reboot; exit }
  $plan = Invoke-RestMethod "$($cfg.api)/api/deploy/plan?asset_tag=$($plan.asset_tag)&force=true"
}
Post "/api/ingest/windows" @{ asset_tag = $plan.asset_tag; stage = 'winpe_start'; details = @{ serial = $serial } }

Say "Mapping $($cfg.share)"
cmd /c "net use W: $($cfg.share) /user:$($cfg.smb_user) $($cfg.smb_password) /persistent:no" | Out-Null
if (-not (Test-Path 'W:\win11\setup.exe')) { Say "W:\win11\setup.exe missing: put the extracted Windows 11 ISO in netboot/smb/win11 on the server." Red; cmd /k; exit }

# Setup language: must be one the media actually contains (a Swedish-only ISO has no en-US; asking for it makes
# Setup stop at the language page). Prefer the configured locale, else the media's first language.
$uiLang = 'en-US'
$available = @()
if (Test-Path 'W:\win11\sources\lang.ini') {
  $section = ''
  foreach ($line in Get-Content 'W:\win11\sources\lang.ini') {
    if ($line -match '^\[(.+)\]') { $section = $Matches[1]; continue }
    if ($section -eq 'Available UI Languages' -and $line -match '^\s*([a-z]{2,3}-[a-z]{2,4})\s*=') { $available += $Matches[1] }
  }
}
if ($available.Count -gt 0) {
  $match = $available | Where-Object { $_ -ieq $plan.locale } | Select-Object -First 1
  $uiLang = if ($match) { $plan.locale } else { $available[0] }
}
Say ("Media languages: {0}; Setup UI language {1}, locale {2}" -f (($available -join ', '), 'none listed')[$available.Count -eq 0], $uiLang, $plan.locale)

# Pick the target disk: largest fixed, non-USB disk
$disk = Get-Disk | Where-Object { $_.BusType -ne 'USB' -and $_.Size -gt 60GB } | Sort-Object Size -Descending | Select-Object -First 1
if (-not $disk) { Say "No internal disk found (VMD/RAID mode? set SATA to AHCI in firmware)." Red; cmd /k; exit }
$uefi = (Get-ItemProperty HKLM:\System\CurrentControlSet\Control).PEFirmwareType -eq 2
$fw = if ($uefi) { 'UEFI' } else { 'BIOS' }
Say ("Target disk {0}: {1} {2:N0} GB, firmware {3}" -f $disk.Number, $disk.FriendlyName, ($disk.Size/1GB), $fw)

# Driver folder: exact, then prefix match (Lenovo machine types share packs), then _generic
$driverPath = $null
if ($plan.driver_folder) {
  $vendorDir = Join-Path 'W:\drivers' ($plan.driver_folder.Split('/')[0])
  $want = $plan.driver_folder.Split('/')[1]
  $exact = Join-Path 'W:\drivers' $plan.driver_folder
  if (Test-Path $exact) { $driverPath = $exact }
  elseif (Test-Path $vendorDir) {
    $cand = Get-ChildItem $vendorDir -Directory | Where-Object { $want.StartsWith($_.Name.Substring(0, [Math]::Min(4, $_.Name.Length))) -or $_.Name.StartsWith($want) } | Select-Object -First 1
    if ($cand) { $driverPath = $cand.FullName }
  }
}
if (-not $driverPath -and (Test-Path 'W:\drivers\_generic')) { $driverPath = 'W:\drivers\_generic' }
Say ("Drivers: {0}" -f (Coalesce $driverPath 'none (Windows Update will have to do)'))

# Build the unattend file
$xml = Get-Content X:\Deploy\autounattend.template.xml -Raw
if ($uefi) {
$diskConfig = @"
<Disk wcm:action="add"><DiskID>$($disk.Number)</DiskID><WillWipeDisk>true</WillWipeDisk>
  <CreatePartitions>
    <CreatePartition wcm:action="add"><Order>1</Order><Type>EFI</Type><Size>260</Size></CreatePartition>
    <CreatePartition wcm:action="add"><Order>2</Order><Type>MSR</Type><Size>16</Size></CreatePartition>
    <CreatePartition wcm:action="add"><Order>3</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>
  </CreatePartitions>
  <ModifyPartitions>
    <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>FAT32</Format><Label>System</Label></ModifyPartition>
    <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>3</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>
  </ModifyPartitions></Disk>
"@
$installTo = "<DiskID>$($disk.Number)</DiskID><PartitionID>3</PartitionID>"
} else {
$diskConfig = @"
<Disk wcm:action="add"><DiskID>$($disk.Number)</DiskID><WillWipeDisk>true</WillWipeDisk>
  <CreatePartitions>
    <CreatePartition wcm:action="add"><Order>1</Order><Type>Primary</Type><Size>500</Size></CreatePartition>
    <CreatePartition wcm:action="add"><Order>2</Order><Type>Primary</Type><Extend>true</Extend></CreatePartition>
  </CreatePartitions>
  <ModifyPartitions>
    <ModifyPartition wcm:action="add"><Order>1</Order><PartitionID>1</PartitionID><Format>NTFS</Format><Label>System</Label><Active>true</Active></ModifyPartition>
    <ModifyPartition wcm:action="add"><Order>2</Order><PartitionID>2</PartitionID><Format>NTFS</Format><Label>Windows</Label><Letter>C</Letter></ModifyPartition>
  </ModifyPartitions></Disk>
"@
$installTo = "<DiskID>$($disk.Number)</DiskID><PartitionID>2</PartitionID>"
}
$imageSelect = ''
$keyXml = ''
if ($plan.plan -eq 'purchased' -and $plan.product_key) {
  $keyXml = "<ProductKey><Key>$($plan.product_key)</Key><WillShowUI>OnError</WillShowUI></ProductKey>"
} elseif ($plan.edition) {
  $imageSelect = "<InstallFrom><MetaData wcm:action=`"add`"><Key>/IMAGE/NAME</Key><Value>Windows 11 $($plan.edition)</Value></MetaData></InstallFrom>"
}
# else: OEM key in firmware, no edition forced -> Setup picks the edition that matches the embedded key
$driverXml = ''
if ($driverPath) {
  $driverXml = "<component name=`"Microsoft-Windows-PnpCustomizationsWinPE`" processorArchitecture=`"amd64`" publicKeyToken=`"31bf3856ad364e35`" language=`"neutral`" versionScope=`"nonSxS`" xmlns:wcm=`"http://schemas.microsoft.com/WMIConfig/2002/State`"><DriverPaths><PathAndCredentials wcm:action=`"add`" wcm:keyValue=`"1`"><Path>$driverPath</Path><Credentials><Domain>$($cfg.server_ip)</Domain><Username>$($cfg.smb_user)</Username><Password>$($cfg.smb_password)</Password></Credentials></PathAndCredentials></DriverPaths></component>"
}
# Windows limits a RunSynchronous <Path> to 259 characters, so this only fetches audit.ps1 (retrying until the network is up)
# and starts it; the script asks the server for the asset tag itself. A real for-loop on purpose: 'break' inside
# ForEach-Object (1..90|%{...}) has no loop to leave and ends the whole command, so audit.ps1 was saved but never run.
# curl.exe ships with Windows 10 1803+; -f leaves no file behind on an HTTP error, $? is its exit status.
$auditCmd = "powershell -nop -ep Bypass -c `"md C:\Refurb -Force|Out-Null;for(`$i=0;`$i -lt 90;`$i++){curl.exe -sfo C:\Refurb\audit.ps1 http://$($cfg.server_ip):$($cfg.http_port)/windows/audit.ps1;if(`$?){break};sleep 5};C:\Refurb\audit.ps1 -Server $($cfg.api)`""
if ($auditCmd.Length -gt 259) { Say "audit command is $($auditCmd.Length) characters, Windows allows 259" Red }
$xml = $xml.Replace('__DISK_CONFIGURATION__', $diskConfig).Replace('__INSTALL_TO__', $installTo).Replace('__IMAGE_SELECT__', $imageSelect)
$xml = $xml.Replace('__PRODUCT_KEY__', $keyXml).Replace('__DRIVER_PATHS__', $driverXml).Replace('__HOSTNAME__', $plan.hostname)
$xml = $xml.Replace('__LOCALE__', $plan.locale).Replace('__UI_LANGUAGE__', $uiLang).Replace('__TIMEZONE__', $plan.timezone)
$xml = $xml.Replace('__AUDIT_COMMAND__', $auditCmd)
Set-Content X:\unattend.xml $xml -Encoding UTF8
Post "/api/ingest/windows" @{ asset_tag = $plan.asset_tag; stage = 'setup_started'; edition = $plan.edition; details = @{ disk = $disk.FriendlyName; uefi = $uefi; drivers = $driverPath } }

Say "Starting Windows Setup. The machine reboots into audit mode on its own; the audit script finishes the job." Green
$p = Start-Process -Wait -PassThru -FilePath 'W:\win11\setup.exe' -ArgumentList '/unattend:X:\unattend.xml', '/noreboot', '/eula', 'accept'
if ($p.ExitCode -ne 0) {
  $errlog = (Get-Content X:\Windows\Panther\setuperr.log -ErrorAction SilentlyContinue | Select-Object -Last 30) -join "`n"
  Post "/api/ingest/windows" @{ asset_tag = $plan.asset_tag; stage = 'failed'; details = @{ error = "setup.exe exit $($p.ExitCode)"; log = $errlog } }
  Say "Setup failed (exit $($p.ExitCode)). See X:\Windows\Panther\setuperr.log" Red; cmd /k; exit
}
Post "/api/ingest/windows" @{ asset_tag = $plan.asset_tag; stage = 'applied'; details = @{} }
wpeutil reboot
