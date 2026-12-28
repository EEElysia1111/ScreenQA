<#
.SYNOPSIS
  Create or remove the "ScreenQA" startup shortcut for ScreenQA for Windows.

.DESCRIPTION
  Creates a shortcut in the current user's Startup folder that launches
  `pythonw.exe screenqa_win.py --minimized` without a console window at logon.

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

$startup = if ($env:SCREENQA_STARTUP_DIR) {
    [IO.Path]::GetFullPath($env:SCREENQA_STARTUP_DIR)
} else {
    [Environment]::GetFolderPath("Startup")
}
$lnkPath = Join-Path $startup "ScreenQA.lnk"
$scriptPath = Join-Path $PSScriptRoot "screenqa_win.py"
$legacyArgs = '"' + $scriptPath + '"'
$launchArgs = $legacyArgs + ' --minimized'
if ($env:SCREENQA_DATA_DIR) {
    $dataDir = [IO.Path]::GetFullPath($env:SCREENQA_DATA_DIR)
    if ($dataDir -ne (Join-Path $PSScriptRoot 'data')) {
        $launchArgs += ' --data-dir "' + $dataDir + '"'
    }
}

if (-not $Pythonw) {
    $Pythonw = (Get-Command "pythonw.exe" -CommandType Application -ErrorAction Stop).Source
}
$Pythonw = (Resolve-Path -LiteralPath $Pythonw).Path

if ($Remove -and -not (Test-Path -LiteralPath $lnkPath)) {
    Write-Host "No startup shortcut found: $lnkPath"
    return
}
if (-not $Remove) {
    if (-not (Test-Path -LiteralPath $scriptPath -PathType Leaf)) {
        throw "screenqa_win.py not found next to this script: $scriptPath"
    }
    [IO.Directory]::CreateDirectory($startup) | Out-Null
}
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($lnkPath)
if (Test-Path -LiteralPath $lnkPath) {
    $isLink = (Get-Item -LiteralPath $lnkPath).Attributes -band [IO.FileAttributes]::ReparsePoint
    $legacyMatch = ($lnk.Arguments -eq $legacyArgs -and $launchArgs -eq ($legacyArgs + ' --minimized'))
    if ($isLink -or $lnk.TargetPath -ne $Pythonw -or ($lnk.Arguments -ne $launchArgs -and -not $legacyMatch)) {
        throw "The existing shortcut belongs to another installation or data directory. It was not changed."
    }
}
if ($Remove) {
    Remove-Item -LiteralPath $lnkPath
    Write-Host "Removed startup shortcut: $lnkPath"
    return
}
$lnk.TargetPath = $Pythonw
$lnk.Arguments = $launchArgs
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
Write-Host "  Args   : $launchArgs"
Write-Host "If pythonw.exe is not in PATH for other users, pass -Pythonw <full path to pythonw.exe>."
