<#
.SYNOPSIS
  Create or remove the "ScreenQA" startup shortcut for ScreenQA for Windows.

.DESCRIPTION
  Creates a shortcut in the current user's Startup folder that launches
  `pythonw.exe screenqa_win.py` without a console window at logon.

.PARAMETER Remove
  Remove the startup shortcut instead of creating it.

.PARAMETER Pythonw
  Path to pythonw.exe. Defaults to `pythonw.exe` resolved from PATH.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\install-autostart.ps1
  powershell -ExecutionPolicy Bypass -File windows\install-autostart.ps1 -Remove
#>
[CmdletBinding()]
param(
    [switch]$Remove,
    [string]$Pythonw = ""
)

$ErrorActionPreference = "Stop"

$startup = [Environment]::GetFolderPath("Startup")
$lnkPath = Join-Path $startup "ScreenQA.lnk"
$scriptPath = Join-Path $PSScriptRoot "screenqa_win.py"

if ($Remove) {
    if (Test-Path -LiteralPath $lnkPath) {
        Remove-Item -LiteralPath $lnkPath -Force
        Write-Host "Removed startup shortcut: $lnkPath"
    } else {
        Write-Host "No startup shortcut found: $lnkPath"
    }
    return
}

if (-not (Test-Path -LiteralPath $scriptPath)) {
    throw "screenqa_win.py not found next to this script: $scriptPath"
}

if (-not $Pythonw) {
    $cmd = Get-Command "pythonw.exe" -ErrorAction SilentlyContinue
    if ($cmd) {
        $Pythonw = $cmd.Source
    } else {
        $Pythonw = "pythonw.exe"
    }
}

$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($lnkPath)
$lnk.TargetPath = $Pythonw
$lnk.Arguments = '"' + $scriptPath + '"'
$lnk.WorkingDirectory = $PSScriptRoot
$lnk.WindowStyle = 7
$lnk.Description = "ScreenQA for Windows - hotkey screenshot question helper"
$lnk.Save()

# Remember the working interpreter for ScreenQA-Windows.vbs (the `pythonw`
# found on PATH may be a different Python without Pillow).
try {
    $cfgDir = Join-Path $env:USERPROFILE ".screenqa"
    if (-not (Test-Path -LiteralPath $cfgDir)) { New-Item -ItemType Directory -Path $cfgDir -Force | Out-Null }
    $cfgFile = Join-Path $cfgDir "pythonw.txt"
    [System.IO.File]::WriteAllText($cfgFile, $Pythonw, (New-Object System.Text.UTF8Encoding($false)))
    Write-Host "Pythonw hint written: $cfgFile"
} catch {
    Write-Warning "Could not write pythonw hint file: $($_.Exception.Message)"
}

Write-Host "Created startup shortcut: $lnkPath"
Write-Host "  Target : $Pythonw"
Write-Host "  Args   : `"$scriptPath`""
Write-Host "If pythonw.exe is not in PATH for other users, pass -Pythonw <full path to pythonw.exe>."
