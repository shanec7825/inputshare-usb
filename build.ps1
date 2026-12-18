$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$f = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319'
if (!(Test-Path -LiteralPath (Join-Path $f 'csc.exe'))) {$f=Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319'}
$wpf = Join-Path $f 'WPF'
$c = @('/nologo','/target:winexe','/optimize+','/utf8output',('/win32manifest:'+(Join-Path $root 'app\app.manifest')),('/out:'+(Join-Path $root 'InputShareDesk.exe')))
foreach ($n in 'PresentationCore','PresentationFramework','WindowsBase'){ $c+='/reference:'+(Join-Path $wpf ($n+'.dll')) }
foreach ($n in 'System.Xaml','System.Web.Extensions','System.Windows.Forms','System.Drawing'){$c+='/reference:'+(Join-Path $f ($n+'.dll'))}
$c+=Join-Path $root 'app\Desk.cs'
& (Join-Path $f 'csc.exe') $c
if ($LASTEXITCODE -ne 0){throw 'WPF build failed'}
Copy-Item -LiteralPath (Join-Path $root 'app\App.config') -Destination (Join-Path $root 'InputShareDesk.exe.config') -Force
Write-Output 'InputShareDesk.exe compiled.'