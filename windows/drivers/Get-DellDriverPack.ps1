<# Download and extract the Dell Windows 11 driver pack for a model into the deploy share.
   Example:  .\Get-DellDriverPack.ps1 -Model "Latitude 7400" -Share "\\192.168.1.10\deploy\drivers"   (or a local path)
   Folder name must match what the API gives WinPE: Dell/<product name with non-alphanumerics as _>  -> Dell\Latitude_7400 #>
param([Parameter(Mandatory)][string]$Model, [string]$Share = "$PSScriptRoot\..\..\netboot\smb\drivers", [string]$Os = 'Windows11')
$ErrorActionPreference = 'Stop'
$tmp = "$env:TEMP\dellcat"; New-Item -ItemType Directory $tmp -Force | Out-Null
Invoke-WebRequest 'https://downloads.dell.com/catalog/DriverPackCatalog.cab' -OutFile "$tmp\cat.cab"
expand "$tmp\cat.cab" "$tmp\DriverPackCatalog.xml" | Out-Null
[xml]$cat = Get-Content "$tmp\DriverPackCatalog.xml"
$pack = $cat.DriverPackManifest.DriverPackage | Where-Object {
  $_.SupportedSystems.Brand.Model.name -contains $Model -and ($_.SupportedOperatingSystems.OperatingSystem | Where-Object { $_.osCode -eq $Os })
} | Sort-Object { [datetime]$_.dateTime } -Descending | Select-Object -First 1
if (-not $pack) { throw "No $Os driver pack for '$Model'. Models look like: $(($cat.DriverPackManifest.DriverPackage.SupportedSystems.Brand.Model.name | Sort-Object -Unique | Select-Object -First 15) -join ', ') ..." }
$url = "https://downloads.dell.com/$($pack.path)"
$dest = Join-Path $Share ("Dell\" + ($Model -replace '[^A-Za-z0-9]+', '_'))
New-Item -ItemType Directory $dest -Force | Out-Null
$file = "$tmp\$(Split-Path $pack.path -Leaf)"
Write-Host "Downloading $url"; Invoke-WebRequest $url -OutFile $file
if ($file -like '*.cab') { expand -F:* $file $dest | Out-Null } else { Start-Process $file -ArgumentList "/s /e=`"$dest`"" -Wait }
Write-Host "Driver pack extracted to $dest" -ForegroundColor Green
