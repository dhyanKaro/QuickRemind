[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$SkipZip
)

# Build the portable QuickRemind release:
#   1. run the unittest suite (unless -SkipTests)
#   2. regenerate assets\quickremind.ico and build\version_info.txt
#   3. build dist\QuickRemind\QuickRemind.exe with PyInstaller (one-folder, windowed)
#   4. copy LICENSE, THIRD_PARTY_NOTICES.txt, START_HERE.txt, licenses\ next to it
#   5. zip it as dist\QuickRemind-<version>-portable.zip and write dist\SHA256SUMS.txt
#
# The build toolchain lives in .venv-build (created on first run from
# requirements.lock + requirements-build.txt) and is never shipped.

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $Root

$Version = (Get-Content (Join-Path $Root "VERSION") -Raw).Trim()
$DevPython = Join-Path $Root ".venv\Scripts\python.exe"
$BuildPython = Join-Path $Root ".venv-build\Scripts\python.exe"

if (-not (Test-Path $BuildPython)) {
    Write-Host "Creating build virtualenv (.venv-build)..."
    & py -3 -m venv (Join-Path $Root ".venv-build")
    if ($LASTEXITCODE -ne 0) { throw "Could not create .venv-build (Python Launcher 'py' with Python 3.14 required)." }
    & $BuildPython -m pip install --disable-pip-version-check -r (Join-Path $Root "requirements.lock") -r (Join-Path $Root "requirements-build.txt")
    if ($LASTEXITCODE -ne 0) { throw "Could not install build dependencies." }
}

if (-not $SkipTests) {
    $TestPython = if (Test-Path $DevPython) { $DevPython } else { $BuildPython }
    Write-Host "Running test suite..."
    & $TestPython -m unittest discover -s tests
    if ($LASTEXITCODE -ne 0) { throw "Tests failed; aborting build." }
}

Write-Host "Generating icon and version resource..."
& $BuildPython (Join-Path $Root "tools\make_icon.py")
if ($LASTEXITCODE -ne 0) { throw "Icon generation failed." }
& $BuildPython (Join-Path $Root "tools\make_version_info.py") (Join-Path $Root "build\version_info.txt")
if ($LASTEXITCODE -ne 0) { throw "Version resource generation failed." }

$DistRoot = Join-Path $Root "dist"
$AppDir = Join-Path $DistRoot "QuickRemind"
$ZipPath = Join-Path $DistRoot ("QuickRemind-{0}-portable.zip" -f $Version)
if (Test-Path $AppDir) { Remove-Item $AppDir -Recurse -Force }
if (Test-Path $ZipPath) { Remove-Item $ZipPath -Force }

Write-Host "Building QuickRemind.exe (PyInstaller, one-folder)..."
& $BuildPython -m PyInstaller --noconfirm --clean --log-level WARN --distpath $DistRoot --workpath (Join-Path $Root "build") (Join-Path $Root "packaging\QuickRemind.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed." }

Copy-Item (Join-Path $Root "LICENSE") $AppDir -Force
Copy-Item (Join-Path $Root "THIRD_PARTY_NOTICES.txt") $AppDir -Force
Copy-Item (Join-Path $Root "START_HERE.txt") $AppDir -Force
Copy-Item (Join-Path $Root "licenses") (Join-Path $AppDir "licenses") -Recurse -Force

if (-not $SkipZip) {
    Write-Host "Packaging portable ZIP..."
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $AppDir,
        $ZipPath,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $true
    )
    $hash = (Get-FileHash $ZipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    $sumName = Split-Path $ZipPath -Leaf
    ("{0}  {1}" -f $hash, $sumName) | Set-Content -Path (Join-Path $DistRoot "SHA256SUMS.txt") -Encoding ascii
    Write-Host ("Portable ZIP: {0} ({1:N1} MB)" -f $ZipPath, ((Get-Item $ZipPath).Length / 1MB))
}

$sizeMb = (Get-ChildItem $AppDir -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
Write-Host ("Portable folder: {0} ({1:N1} MB uncompressed) - QuickRemind {2}" -f $AppDir, $sizeMb, $Version)
