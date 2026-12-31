[CmdletBinding()]
param(
    [switch]$SkipTests,
    [switch]$SkipZip,
    [switch]$Sign
)

function Find-SignTool {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($root in @("${env:ProgramFiles(x86)}\Windows Kits\10\bin", "$env:ProgramFiles\Windows Kits\10\bin")) {
        if (-not (Test-Path $root)) { continue }
        $found = Get-ChildItem $root -Recurse -Filter signtool.exe -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match '\\x64\\' } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

function Invoke-CodeSign([string]$ExePath) {
    $signtool = Find-SignTool
    if (-not $signtool) {
        throw "signtool.exe was not found. Install the Windows SDK signing tools or remove -Sign."
    }
    $timestampUrl = if ($env:QUICKREMIND_SIGN_TIMESTAMP_URL) { $env:QUICKREMIND_SIGN_TIMESTAMP_URL } else { "http://timestamp.digicert.com" }
    $common = @("sign", "/fd", "SHA256", "/tr", $timestampUrl, "/td", "SHA256")
    $thumbprint = $env:QUICKREMIND_SIGN_THUMBPRINT
    $pfx = $env:QUICKREMIND_SIGN_PFX
    if ($thumbprint) {
        Write-Host "Signing QuickRemind.exe with certificate thumbprint from the Windows certificate store..."
        & $signtool @common /sha1 $thumbprint $ExePath
    } elseif ($pfx) {
        $pfxPassword = $env:QUICKREMIND_SIGN_PFX_PASSWORD
        if (-not $pfxPassword) { throw "Set QUICKREMIND_SIGN_PFX_PASSWORD when using QUICKREMIND_SIGN_PFX." }
        Write-Host "Signing QuickRemind.exe with certificate file $pfx..."
        & $signtool @common /f $pfx /p $pfxPassword $ExePath
    } else {
        throw "Set QUICKREMIND_SIGN_THUMBPRINT (certificate store) or QUICKREMIND_SIGN_PFX + QUICKREMIND_SIGN_PFX_PASSWORD before using -Sign."
    }
    if ($LASTEXITCODE -ne 0) { throw "signtool failed to sign QuickRemind.exe." }
    & $signtool verify /pa $ExePath
    if ($LASTEXITCODE -ne 0) { throw "Signature verification failed for QuickRemind.exe." }
    Write-Host "QuickRemind.exe signed and verified."
}

# Build the portable QuickRemind release:
#   1. run the unittest suite (unless -SkipTests)
#   2. regenerate assets\quickremind.ico and build\version_info.txt
#   3. build dist\QuickRemind\QuickRemind.exe with PyInstaller (one-folder, windowed)
#   4. copy LICENSE, THIRD_PARTY_NOTICES.txt, START_HERE.txt, licenses\ next to it
#   5. optionally Authenticode-sign QuickRemind.exe with -Sign (see README "Code signing")
#   6. zip it as dist\QuickRemind-<version>-portable.zip and write dist\SHA256SUMS.txt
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
    if ($LASTEXITCODE -ne 0) { throw "Could not create .venv-build (Python 3.11-3.15 required; 3.14 is used for official builds)." }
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

if ($Sign) {
    Invoke-CodeSign (Join-Path $AppDir "QuickRemind.exe")
}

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
