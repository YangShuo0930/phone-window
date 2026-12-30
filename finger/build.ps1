# Builds phone_finger.exe with the C# compiler that comes with Windows. Nothing is downloaded or installed.
$ErrorActionPreference = 'Stop'
$here = Split-Path -Parent $MyInvocation.MyCommand.Path
$out = Join-Path (Split-Path -Parent $here) 'phone_finger.exe'
$meta = Join-Path $env:WINDIR 'System32\WinMetadata'
$gac = Join-Path $env:WINDIR 'Microsoft.NET\assembly\GAC_MSIL'
$refs = 'Windows.Foundation', 'Windows.Devices', 'Windows.Storage', 'Windows.Security' | ForEach-Object { "/r:$meta\$_.winmd" }
$refs += 'System.Runtime', 'System.Runtime.InteropServices.WindowsRuntime' | ForEach-Object {
    '/r:' + (Get-ChildItem "$gac\$_\v4*\$_.dll" | Select-Object -First 1).FullName
}
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /optimize /target:winexe /platform:x64 "/out:$out" $refs (Join-Path $here 'phone_finger.cs')
if ($LASTEXITCODE) { throw 'phone_finger.exe was not built.' }
"built: $out"
