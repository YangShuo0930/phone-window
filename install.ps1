# Sets the phone window up in this folder. Run it again after moving the folder.
#   powershell -ExecutionPolicy Bypass -File install.ps1                      Python packages and a Start menu entry
#   ... install.ps1 -StartWithWindows                                        also opens it when you sign in
#   ... install.ps1 -Skill                                                   also lets Claude Code use the phone (a personal skill)
#   ... install.ps1 -Undo                                                    takes shortcuts and the skill away again
param([switch]$StartWithWindows, [switch]$Skill, [switch]$Undo, [switch]$NoPackages, [string]$SkillFolder = (Join-Path $HOME '.claude\skills\iphone-control'))
$ErrorActionPreference = 'Stop'
$tool = Split-Path -Parent $MyInvocation.MyCommand.Path
$name = 'Phone Window.lnk'
$menu = Join-Path ([Environment]::GetFolderPath('Programs')) $name
$start = Join-Path ([Environment]::GetFolderPath('Startup')) $name

if ($Undo) {
    foreach ($file in $menu, $start, (Join-Path $SkillFolder 'SKILL.md')) {
        if (Test-Path -LiteralPath $file) { Remove-Item -LiteralPath $file; "removed: $file" }
    }
    'Now you can delete this folder.'
    return
}

$python = Join-Path $tool '.venv\Scripts\python.exe'
if (-not $NoPackages) {
    if (-not (Test-Path -LiteralPath $python)) {
        $launcher = Get-Command py -ErrorAction SilentlyContinue
        if ($launcher) { & py -3.12 -m venv (Join-Path $tool '.venv') } else { & python -m venv (Join-Path $tool '.venv') }
        if ($LASTEXITCODE -or -not (Test-Path -LiteralPath $python)) { throw 'Python 3.12 (64-bit) from python.org is needed.' }
    }
    & $python -m pip install --disable-pip-version-check -r (Join-Path $tool 'requirements.txt')
    if ($LASTEXITCODE) { throw 'The packages could not be installed, see above.' }
}
if (-not (Test-Path -LiteralPath $python)) { throw 'No .venv here yet: run install.ps1 without -NoPackages.' }

$shell = New-Object -ComObject WScript.Shell
$places = @($menu)
if ($StartWithWindows) { $places += $start }
foreach ($place in $places) {
    $link = $shell.CreateShortcut($place)
    $link.TargetPath = Join-Path $tool '.venv\Scripts\pythonw.exe'
    $link.Arguments = '-W ignore "' + (Join-Path $tool 'phone_window.py') + '"'
    $link.WorkingDirectory = $tool
    $link.IconLocation = (Join-Path $tool 'open-phone.ico') + ',0'
    $link.Save()
    "shortcut: $place"
}

if ($Skill) {
    New-Item -ItemType Directory -Force $SkillFolder | Out-Null
    $text = [IO.File]::ReadAllText((Join-Path $tool 'skill\iphone-control\SKILL.md'))
    $text = $text.Replace('{{PHONE}}', (Join-Path $tool 'phone.cmd'))
    [IO.File]::WriteAllText((Join-Path $SkillFolder 'SKILL.md'), $text, (New-Object Text.UTF8Encoding $false))
    "skill: $SkillFolder"
}
'Done.'
