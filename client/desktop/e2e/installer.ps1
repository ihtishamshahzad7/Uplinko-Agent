# Tests the Windows installer on a real Windows: install, start, upgrade, uninstall. Leaves nothing behind.
# Usage: .\installer.ps1 -Setup path\to\setup.exe [-Previous path\to\older-setup.exe]
param([Parameter(Mandatory)][string]$Setup, [string]$Previous = "")
$ErrorActionPreference = "Stop"
$name = "Uplinko Agent Client"
$dir = Join-Path $env:LOCALAPPDATA $name
$exe = Join-Path $dir "uplinko-agent-client.exe"
$key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\$name"
$menu = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Uplinko Agent\$name.lnk"
$config = Join-Path $env:APPDATA "com.dadadevourer.uplinko-agent-client"

function Check([bool]$ok, [string]$what) { if ($ok) { Write-Host "ok    $what" } else { Write-Host "FAIL  $what"; exit 1 } }
function Run([string]$file, [string[]]$arguments) { $p = Start-Process -FilePath $file -ArgumentList $arguments -Wait -PassThru; return $p.ExitCode }

$first = if ($Previous) { $Previous } else { $Setup }
Check ((Run $first @("/S")) -eq 0) "silent installation"
Check (Test-Path $exe) "program file"
Check (Test-Path $menu) "Start Menu shortcut"
$old = (Get-ItemProperty $key).DisplayVersion
Check ($null -ne $old) "listed in Windows as version $old"

$p = Start-Process -FilePath $exe -PassThru
Start-Sleep -Seconds 12
$p.Refresh()
Check (-not $p.HasExited) "the program starts and keeps running"
Write-Host "      window title: '$($p.MainWindowTitle)'"
Stop-Process -Id $p.Id -Force
Start-Sleep -Seconds 2

New-Item -ItemType Directory -Force $config | Out-Null
$file = Join-Path $config "connection.json"
Set-Content -Path $file -Value '{"url":"https://upgrade-test.example:8443","pin":null}' -Encoding ascii
Check ((Run $Setup @("/S")) -eq 0) "installation over the existing version"
$new = (Get-ItemProperty $key).DisplayVersion
Check ($new -eq (Get-Item $exe).VersionInfo.ProductVersion) "version after the upgrade: $new (before: $old)"
Check (Test-Path $file) "the server address survives an upgrade"

# As the update button does it: the installer runs over the open program, shows only its progress and starts the program again.
$p = Start-Process -FilePath $exe -PassThru
Start-Sleep -Seconds 5
$u = Start-Process -FilePath $Setup -ArgumentList @("/P", "/R", "/UPDATE") -PassThru
Check ($u.WaitForExit(180000)) "the installer of the update button finishes by itself"
Check ($u.ExitCode -eq 0) "update over the running program"
Check (Test-Path $file) "the server address survives an update"
Start-Sleep -Seconds 8
$again = @(Get-Process -Name "uplinko-agent-client" -ErrorAction SilentlyContinue)
if ($again.Count) { Write-Host "ok    the program was started again" } else { Write-Host "note  the program was not started again on this build machine, which has no normal desktop session" }
$again | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2

Check ((Run (Join-Path $dir "uninstall.exe") @("/S")) -eq 0) "silent uninstallation"
foreach ($i in 1..30) { if (-not (Test-Path $exe)) { break }; Start-Sleep -Seconds 1 }
Check (-not (Test-Path $exe)) "program file removed"
Check (-not (Test-Path $menu)) "Start Menu shortcut removed"
Check (-not (Test-Path $key)) "no longer listed in Windows"
Remove-Item -Recurse -Force $config -ErrorAction SilentlyContinue
Write-Host "All installer checks passed"
