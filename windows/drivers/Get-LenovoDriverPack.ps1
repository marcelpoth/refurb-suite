<# Download the Lenovo SCCM driver pack for a machine type (first 4 chars of the DMI product name, e.g. 20L5) into the deploy share.
   Example: .\Get-LenovoDriverPack.ps1 -MachineType 20L5 -Share \\192.168.1.10\deploy\drivers
   WinPE matches folders by 4-character prefix, so Lenovo\20L5 serves 20L5xxxx machines. #>
param([Parameter(Mandatory)][string]$MachineType, [string]$Share = "$PSScriptRoot\..\..\netboot\smb\drivers", [string]$Os = 'win11')
$ErrorActionPreference = 'Stop'
[xml]$cat = (Invoke-WebRequest 'https://download.lenovo.com/cdrt/td/catalogv2.xml' -UseBasicParsing).Content
$model = $cat.ModelList.Model | Where-Object { $_.Types.Type -contains $MachineType.ToUpper() } | Select-Object -First 1
if (-not $model) { throw "Machine type $MachineType not in Lenovo catalog" }
$pack = $model.SCCM | Where-Object { $_.os -eq $Os } | Sort-Object version -Descending | Select-Object -First 1
if (-not $pack) { throw "No $Os SCCM pack for $($model.name)" }
$url = $pack.'#text'
$tmp = "$env:TEMP\$(Split-Path $url -Leaf)"
Write-Host "Downloading $($model.name): $url"; Invoke-WebRequest $url -OutFile $tmp
$dest = Join-Path $Share "Lenovo\$($MachineType.ToUpper())"
New-Item -ItemType Directory $dest -Force | Out-Null
Start-Process $tmp -ArgumentList "/VERYSILENT /DIR=`"$dest`" /EXTRACT=YES" -Wait
Write-Host "Driver pack extracted to $dest" -ForegroundColor Green
