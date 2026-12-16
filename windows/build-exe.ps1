<#
.SYNOPSIS
  用 PyInstaller 构建 ScreenQA Windows 便携版 exe（单文件、无控制台窗口）。

.DESCRIPTION
  把 windows\screenqa_win.py 打成单文件 exe（onefile, --windowed）。
  knowledge.py 与 screenqa_win.py 同目录，会自动打进包；assets\screenqa.ico 同时用作
  exe 文件图标与窗口图标（_apply_icon 从 _MEIPASS\assets 读取）。
  默认输出到仓库 dist\windows\ScreenQA.exe；可用 -OutDir 指定（例如 ../../release/windows）。
  构建前请确认已安装：Python 3.14 + Pillow + pyinstaller（pip install pillow pyinstaller）。
  numpy 被显式排除：Pillow 仅在类型检查时引用它，排除后 exe 小约 11 MB，不影响功能。

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\build-exe.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File windows\build-exe.ps1 -OutDir ..\..\release\windows
#>
[CmdletBinding()]
param(
    [string]$Python = '',
    [string]$Source = '',
    [string]$Name = 'ScreenQA',
    [string]$OutDir = '',
    [string]$Icon = '',
    [string]$VersionFile = '',
    [switch]$Onedir,
    [switch]$NoExcludeNumpy,
    [switch]$NoUpx,
    [switch]$SkipClean
)

$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$repo = (Resolve-Path (Join-Path $here '..')).Path

if (-not $Source) { $Source = Join-Path $here 'screenqa_win.py' }
$Source = (Resolve-Path $Source).Path
$sourceDir = Split-Path $Source -Parent
$assetsDir = Join-Path $here 'assets'

if (-not $OutDir) { $OutDir = Join-Path $repo 'dist\windows' }
if (-not [System.IO.Path]::IsPathRooted($OutDir)) { $OutDir = Join-Path $repo $OutDir }
$OutDir = [System.IO.Path]::GetFullPath($OutDir)
$distDir = $OutDir
$buildDir = Join-Path $OutDir 'build'
$specDir = Join-Path $OutDir 'spec'

if (-not $VersionFile) { $VersionFile = Join-Path $here 'version_info.txt' }
$VersionFile = (Resolve-Path $VersionFile).Path

$iconFile = ''
$appIcon = Join-Path $assetsDir 'screenqa.ico'
if ($Icon) {
    $iconFile = (Resolve-Path $Icon).Path
} elseif (Test-Path -LiteralPath $appIcon) {
    $iconFile = $appIcon
}

if (-not $Python) {
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $Python = $cmd.Source }
}
if (-not $Python -or -not (Test-Path -LiteralPath $Python)) {
    throw "Python not found. Install Python 3.10+ (with Pillow + pyinstaller) or pass -Python <path-to-python.exe>."
}
if (-not (Test-Path -LiteralPath $Source)) { throw "Source not found: $Source" }

New-Item -ItemType Directory -Force -Path $distDir, $buildDir, $specDir | Out-Null

$pyiArgs = @(
    '-m', 'PyInstaller',
    '--noconfirm',
    '--windowed',
    '--name', $Name,
    '--version-file', $VersionFile,
    '--distpath', $distDir,
    '--workpath', $buildDir,
    '--specpath', $specDir
)
if (-not $SkipClean) { $pyiArgs += '--clean' }
if ($Onedir) { $pyiArgs += '--onedir' } else { $pyiArgs += '--onefile' }
if ($iconFile) { $pyiArgs += @('--icon', $iconFile) }
if (-not $NoExcludeNumpy) { $pyiArgs += @('--exclude-module', 'numpy') }
if (-not $NoUpx) { $pyiArgs += '--noupx' }
if (Test-Path -LiteralPath $assetsDir) {
    $pyiArgs += @('--add-data', "$assetsDir;assets")
}
$pyiArgs += $Source

Write-Host "== Build ScreenQA =="
Write-Host "python : $Python"
Write-Host "source : $Source"
Write-Host "out    : $OutDir"
Write-Host "mode   : $(if ($Onedir) { 'onedir' } else { 'onefile' })  icon: $(if ($iconFile) { $iconFile } else { '(none)' })"

$sw = [System.Diagnostics.Stopwatch]::StartNew()
Push-Location $sourceDir
try {
    & $Python @pyiArgs
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}
$sw.Stop()
if ($code -ne 0) { throw "PyInstaller failed with exit code $code" }

if ($Onedir) {
    $appDir = Join-Path $distDir $Name
    $exe = Join-Path $appDir "$Name.exe"
    $total = (Get-ChildItem -LiteralPath $appDir -Recurse -File | Measure-Object Length -Sum).Sum
    $files = (Get-ChildItem -LiteralPath $appDir -Recurse -File).Count
    Write-Host ("OK onedir: {0}  ({1:N2} MB total, {2} files, build {3:N1}s)" -f $appDir, ($total / 1MB), $files, $sw.Elapsed.TotalSeconds)
    Write-Host "Run: $exe"
} else {
    $exe = Join-Path $distDir "$Name.exe"
    $fi = Get-Item -LiteralPath $exe
    $hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
    Write-Host ("OK onefile: {0}  ({1:N2} MB, build {2:N1}s)" -f $exe, ($fi.Length / 1MB), $sw.Elapsed.TotalSeconds)
    Write-Host "SHA256: $hash"
    Write-Host "Smoke:  & '$exe' --version   # windowed exe: verify exit code 0; stdout is not visible"
}
