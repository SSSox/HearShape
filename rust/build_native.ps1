<#
.SYNOPSIS
    Build, test, lint, and stage the HearShape native Rust DSP library (hearshape_native.dll).
.DESCRIPTION
    Auto-discovers installed MSVC link.exe and Windows SDK libraries when running outside
    a Developer Command Prompt, executes unit tests, doc tests, and strict clippy checks,
    then compiles a portable x86-64 release build with LTO into native/.
    Pass -NativeCpu to opt into host-specific CPU instructions (-C target-cpu=native).
#>
[CmdletBinding()]
param(
    [switch]$SkipChecks,
    [switch]$NativeCpu,
    [switch]$PortableCpu
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RustDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectDir = Split-Path -Parent $RustDir
$NativeDir = Join-Path $ProjectDir "native"

function Configure-MsvcEnv {
    if (Get-Command link.exe -ErrorAction SilentlyContinue) {
        return
    }
    $vsRoots = @(
        "C:\Program Files\Microsoft Visual Studio",
        "C:\Program Files (x86)\Microsoft Visual Studio"
    )
    $vcBin = $null
    $vcLib = $null
    foreach ($root in $vsRoots) {
        if (-not (Test-Path $root)) { continue }
        $links = Get-ChildItem -Path (Join-Path $root "*\*\VC\Tools\MSVC\*\bin\Hostx64\x64\link.exe") -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending
        if ($links) {
            $vcBin = $links[0].DirectoryName
            $msvcVerDir = Split-Path (Split-Path (Split-Path $vcBin -Parent) -Parent) -Parent
            $candidateLib = Join-Path $msvcVerDir "lib\x64"
            if (Test-Path $candidateLib) {
                $vcLib = $candidateLib
            }
            break
        }
    }
    $sdkBase = "C:\Program Files (x86)\Windows Kits\10\Lib"
    $sdkUm = $null
    $sdkUcrt = $null
    if (Test-Path $sdkBase) {
        $versions = Get-ChildItem -Path $sdkBase -Directory | Sort-Object Name -Descending
        foreach ($ver in $versions) {
            $um = Join-Path $ver.FullName "um\x64"
            $ucrt = Join-Path $ver.FullName "ucrt\x64"
            if ((Test-Path $um) -and (Test-Path $ucrt)) {
                $sdkUm = $um
                $sdkUcrt = $ucrt
                break
            }
        }
    }
    if ($vcBin) {
        $env:PATH = "$vcBin;$env:PATH"
    }
    $libParts = @($vcLib, $sdkUm, $sdkUcrt) | Where-Object { $_ }
    if ($libParts.Count -gt 0) {
        $joined = $libParts -join ";"
        $env:LIB = if ($env:LIB) { "$joined;$env:LIB" } else { $joined }
    }
}

Configure-MsvcEnv
$env:CARGO_INCREMENTAL = "0"

Push-Location $RustDir
try {
    if (-not $SkipChecks) {
        Write-Host "[1/4] Running cargo test --all-targets ..." -ForegroundColor Cyan
        cargo test --all-targets
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

        Write-Host "[2/4] Running cargo test --doc ..." -ForegroundColor Cyan
        cargo test --doc
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

        Write-Host "[3/4] Running cargo clippy --all-targets -- -D warnings ..." -ForegroundColor Cyan
        cargo clippy --all-targets -- -D warnings
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }

    Write-Host "[4/4] Building release hearshape_native.dll ..." -ForegroundColor Cyan
    if ($NativeCpu -and -not $PortableCpu) {
        Write-Host "  Target CPU: native (host-specific instructions)" -ForegroundColor Yellow
        $env:RUSTFLAGS = "-C target-cpu=native"
    } else {
        Write-Host "  Target CPU: portable x86-64 baseline (no AVX-512)" -ForegroundColor Cyan
        $env:RUSTFLAGS = "-C target-cpu=x86-64"
    }
    cargo build --release
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

    $builtDll = Join-Path $RustDir "target\release\hearshape_native.dll"
    if (-not (Test-Path $builtDll)) {
        throw "Expected DLL not found at $builtDll"
    }
    New-Item -ItemType Directory -Force -Path $NativeDir | Out-Null
    $destDll = Join-Path $NativeDir "hearshape_native.dll"
    try {
        Copy-Item -Force $builtDll $destDll
    } catch [System.IO.IOException] {
        # On Windows, a running HearShape instance locks the loaded DLL against overwrite,
        # but renaming it out of the way to TEMP succeeds and lets the new DLL be staged cleanly.
        $stale = Join-Path $env:TEMP ("hearshape_native_stale_" + [guid]::NewGuid().ToString("N") + ".dll")
        Move-Item -Force $destDll $stale
        Copy-Item -Force $builtDll $destDll
        Write-Host "  Replaced active DLL cleanly (previous image moved to $stale)" -ForegroundColor Yellow
    }
    $sizeKb = [math]::Round((Get-Item $destDll).Length / 1KB, 1)
    Write-Host "Built and staged $destDll ($sizeKb KB)" -ForegroundColor Green
} finally {
    Pop-Location
}
