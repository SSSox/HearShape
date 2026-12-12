<#
.SYNOPSIS
    Put a private Python runtime with every HearShape dependency into <AppDir>\python.
.DESCRIPTION
    With this folder next to HearShape.exe the app starts on a machine that has no Python
    and needs no network on first launch.
    1. Downloads the official Windows embeddable package from python.org and checks its SHA-256.
    2. Lets that interpreter see its own site-packages and the app folder.
    3. Installs requirements-lock.txt with --require-hashes, plus pip for optional packages.
    4. Imports the core packages with the new interpreter to prove the runtime is complete.
.EXAMPLE
    powershell -ExecutionPolicy Bypass -File .\build_python_runtime.ps1 -AppDir .\dist\stage\HearShape-v0.2.1
#>
param(
    [Parameter(Mandatory = $true)][string]$AppDir,
    [string]$CacheDir = ""
)

$ErrorActionPreference = "Stop"

# Pinned inputs. To move to another Python or pip, change the version and the hash together;
# python.org lists the SHA-256 on the release page, pypi.org on the file page.
$PythonVersion = "3.14.11"
$PythonSha256 = "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964"
$PipVersion = "26.3.1"
$PipSha256 = "5a08f47025d7d2502ca1434017098ba9ad26ab253cbfde8065aa4accc0d22afb"
$CoreImportCheck = "import aiohttp, fastapi, uvicorn, numpy, pyaudiowpatch, shazamio"

$AppDir = (Resolve-Path $AppDir).Path
$lockFile = Join-Path $AppDir "requirements-lock.txt"
if (-not (Test-Path $lockFile)) { throw "requirements-lock.txt not found in $AppDir" }
if (-not $CacheDir) { $CacheDir = Join-Path ([System.IO.Path]::GetTempPath()) "hearshape-python-runtime" }
New-Item -ItemType Directory -Path $CacheDir -Force | Out-Null

function Get-VerifiedFile {
    param([string]$Url, [string]$Sha256)
    $target = Join-Path $CacheDir ([System.IO.Path]::GetFileName($Url))
    if (-not (Test-Path $target) -or (Get-FileHash $target -Algorithm SHA256).Hash -ne $Sha256) {
        Write-Host "  Downloading $Url"
        Invoke-WebRequest -Uri $Url -OutFile $target -UseBasicParsing
    }
    $actual = (Get-FileHash $target -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $Sha256) {
        Remove-Item -Force $target
        throw "SHA-256 mismatch for $Url`n  expected $Sha256`n  actual   $actual"
    }
    return $target
}

$pythonZip = Get-VerifiedFile -Url "https://www.python.org/ftp/python/$PythonVersion/python-$PythonVersion-embed-amd64.zip" -Sha256 $PythonSha256
$pipWheel = Get-VerifiedFile -Url "https://files.pythonhosted.org/packages/py3/p/pip/pip-$PipVersion-py3-none-any.whl" -Sha256 $PipSha256

$pythonDir = Join-Path $AppDir "python"
if (Test-Path $pythonDir) { Remove-Item -Recurse -Force $pythonDir }
Add-Type -AssemblyName System.IO.Compression.FileSystem
[System.IO.Compression.ZipFile]::ExtractToDirectory($pythonZip, $pythonDir)
$pythonExe = Join-Path $pythonDir "python.exe"

# The embeddable package reads its module path only from this file: the standard library,
# its own packages, and the app folder one level up (app.py imports its sibling modules).
$pthFile = @(Get-ChildItem -Path $pythonDir -Filter "python*._pth")
if ($pthFile.Count -ne 1) { throw "Expected one python*._pth in $pythonDir, found $($pthFile.Count)" }
$stdlibZip = @(Get-ChildItem -Path $pythonDir -Filter "python*.zip")[0].Name
@($stdlibZip, ".", "Lib\site-packages", "..") | Set-Content -Path $pthFile[0].FullName -Encoding ascii

function Invoke-Pip {
    param([string[]]$PipArgs)
    # A wheel is a zip, and pip runs straight from its own wheel before it is installed.
    & $pythonExe (Join-Path $pipWheel "pip") @PipArgs
    if ($LASTEXITCODE -ne 0) { throw "pip $($PipArgs -join ' ') failed ($LASTEXITCODE)" }
}

$common = @("--no-warn-script-location", "--disable-pip-version-check", "--no-compile", "--only-binary=:all:")
Invoke-Pip -PipArgs (@("install", "--require-hashes", "-r", $lockFile) + $common)
# pip will not replace itself while it runs from the wheel; a pure-Python wheel installs by unpacking.
[System.IO.Compression.ZipFile]::ExtractToDirectory($pipWheel, (Join-Path $pythonDir "Lib\site-packages"))

# Launchers in Scripts\ hold the absolute path of this build folder and would not run elsewhere.
$scriptsDir = Join-Path $pythonDir "Scripts"
if (Test-Path $scriptsDir) { Remove-Item -Recurse -Force $scriptsDir }
Get-ChildItem -Path $pythonDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

Push-Location $AppDir
try {
    & $pythonExe -c $CoreImportCheck
    if ($LASTEXITCODE -ne 0) { throw "The bundled Python cannot import the core packages" }
    & $pythonExe -m pip --version | Out-Null
    if ($LASTEXITCODE -ne 0) { throw "pip does not run in the bundled Python" }
} finally {
    Pop-Location
}
Get-ChildItem -Path $pythonDir -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force

$sizeMb = [math]::Round(((Get-ChildItem -Path $pythonDir -Recurse -File | Measure-Object Length -Sum).Sum / 1MB), 1)
Write-Host "  Bundled Python $PythonVersion with dependencies: $pythonDir ($sizeMb MB)" -ForegroundColor Green
