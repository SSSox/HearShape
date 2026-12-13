<#
.SYNOPSIS
    Build self-signed Windows 10/11 HearShape.exe launcher, portable ZIP, and standalone Setup installer EXE.
.DESCRIPTION
    1. Builds native Rust HearShape.exe launcher (portable x86-64 baseline; supports optional x86/arm64 Rust targets).
    2. Creates or reuses a local self-signed Authenticode code-signing certificate in Cert:\CurrentUser\My
       and exports ONLY the public certificate (.cer) into dist/.
    3. Signs HearShape.exe before packaging it into a clean git-archive release ZIP (zero secrets/logs/caches).
    4. Embeds the clean ZIP into the standalone native HearShape-<Version>-Setup.exe installer and signs it.
    5. Verifies Authenticode signatures and writes SHA-256 checksums for every artifact.
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Ref = "HEAD",
    [string]$CertSubject = "CN=HearShape Self-Signed (SSSox)",
    [switch]$SkipSign,
    [switch]$SkipPythonRuntime,
    [switch]$BuildAllInstalledTargets
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path

# The version comes from the VERSION file of the ref being packaged.
if (-not $Version) {
    $Version = "v" + "$(git -C $repoRoot show "${Ref}:VERSION")".Trim()
    if ($Version -eq "v") { throw "Ref '$Ref' has no VERSION file; pass -Version." }
}
$distDir = Join-Path $repoRoot "dist"
New-Item -ItemType Directory -Path $distDir -Force | Out-Null

function Configure-MsvcEnv {
    param([string]$Arch = "x64")
    $existingLink = Get-Command link.exe -ErrorAction SilentlyContinue
    if ($existingLink -and $existingLink.Source -match "\\Hostx64\\$Arch\\link\.exe$" -and $env:LIB) {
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
        $links = Get-ChildItem -Path (Join-Path $root "*\*\VC\Tools\MSVC\*\bin\Hostx64\$Arch\link.exe") -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending
        if ($links) {
            $vcBin = $links[0].DirectoryName
            $msvcVerDir = Split-Path (Split-Path (Split-Path $vcBin -Parent) -Parent) -Parent
            $candidateLib = Join-Path $msvcVerDir "lib\$Arch"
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
            $um = Join-Path $ver.FullName "um\$Arch"
            $ucrt = Join-Path $ver.FullName "ucrt\$Arch"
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
        $env:LIB = ($libParts -join ";")
    }
}

function Find-SignTool {
    $cmd = Get-Command signtool.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $sdkBin = "C:\Program Files (x86)\Windows Kits\10\bin"
    if (Test-Path $sdkBin) {
        $found = Get-ChildItem -Path $sdkBin -Filter "signtool.exe" -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\x64\\signtool\.exe$" } |
            Sort-Object FullName -Descending |
            Select-Object -First 1
        if ($found) { return $found.FullName }
    }
    return $null
}

function New-EphemeralCodeSignCert {
    param([string]$Subject)
    $rsa = [System.Security.Cryptography.RSA]::Create(2048)
    $req = New-Object System.Security.Cryptography.X509Certificates.CertificateRequest(
        $Subject,
        $rsa,
        [System.Security.Cryptography.HashAlgorithmName]::SHA256,
        [System.Security.Cryptography.RSASignaturePadding]::Pkcs1
    )
    $basic = New-Object System.Security.Cryptography.X509Certificates.X509BasicConstraintsExtension($false, $false, 0, $true)
    $usage = New-Object System.Security.Cryptography.X509Certificates.X509KeyUsageExtension(
        [System.Security.Cryptography.X509Certificates.X509KeyUsageFlags]::DigitalSignature,
        $true
    )
    $oids = New-Object System.Security.Cryptography.OidCollection
    [void]$oids.Add((New-Object System.Security.Cryptography.Oid("1.3.6.1.5.5.7.3.3")))
    $eku = New-Object System.Security.Cryptography.X509Certificates.X509EnhancedKeyUsageExtension($oids, $true)
    $req.CertificateExtensions.Add($basic)
    $req.CertificateExtensions.Add($usage)
    $req.CertificateExtensions.Add($eku)
    $now = [DateTimeOffset]::UtcNow
    $cert = $req.CreateSelfSigned($now.AddMinutes(-5), $now.AddYears(2))
    # A one-off password: the PFX lands in %TEMP% for signtool and must not be openable by anyone who knows the script.
    $randomBytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($randomBytes) } finally { $rng.Dispose() }
    $pfxPass = -join ($randomBytes | ForEach-Object { $_.ToString("x2") })
    $pfxBytes = $cert.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Pfx, $pfxPass)
    $flags = [System.Security.Cryptography.X509Certificates.X509KeyStorageFlags]::Exportable
    $reloaded = New-Object System.Security.Cryptography.X509Certificates.X509Certificate2($pfxBytes, $pfxPass, $flags)
    return @{ Cert = $reloaded; PfxBytes = $pfxBytes; PfxPass = $pfxPass }
}

function Get-OrCreateSelfSignedCert {
    param([string]$Subject)
    try {
        $existing = Get-ChildItem -Path Cert:\CurrentUser\My -CodeSigningCert -ErrorAction Stop |
            Where-Object { $_.Subject -eq $Subject -and $_.NotAfter -gt (Get-Date).AddDays(7) } |
            Sort-Object NotAfter -Descending |
            Select-Object -First 1
        if ($existing) {
            return @{ Cert = $existing; PfxBytes = $null; PfxPass = $null }
        }
        Write-Host "  Creating local self-signed code-signing certificate in CurrentUser\My: $Subject" -ForegroundColor Cyan
        $created = New-SelfSignedCertificate `
            -Type CodeSigningCert `
            -Subject $Subject `
            -CertStoreLocation Cert:\CurrentUser\My `
            -KeyAlgorithm RSA `
            -KeyLength 2048 `
            -HashAlgorithm SHA256 `
            -NotAfter (Get-Date).AddYears(2)
        return @{ Cert = $created; PfxBytes = $null; PfxPass = $null }
    } catch {
        Write-Host "  CurrentUser cert store unavailable; creating ephemeral RSA-2048 self-signed cert ($Subject)" -ForegroundColor Yellow
        return New-EphemeralCodeSignCert -Subject $Subject
    }
}

function Sign-Binary {
    param(
        [string]$FilePath,
        [hashtable]$CertBundle
    )
    $certObj = $CertBundle.Cert
    $signTool = Find-SignTool
    if ($CertBundle.PfxBytes -and $signTool) {
        $tmpPfx = Join-Path $env:TEMP ("hearshape_sign_" + [guid]::NewGuid().ToString("N") + ".pfx")
        try {
            [System.IO.File]::WriteAllBytes($tmpPfx, $CertBundle.PfxBytes)
            & $signTool sign /fd SHA256 /f $tmpPfx /p $CertBundle.PfxPass /d "HearShape" $FilePath | Out-Null
            if ($LASTEXITCODE -ne 0) {
                throw "signtool.exe failed for $FilePath (exit=$LASTEXITCODE)"
            }
        } finally {
            if (Test-Path $tmpPfx) { Remove-Item -Force $tmpPfx -ErrorAction SilentlyContinue }
        }
        $sig = Get-AuthenticodeSignature -FilePath $FilePath
    } else {
        $sig = Set-AuthenticodeSignature -FilePath $FilePath -Certificate $certObj -HashAlgorithm SHA256
    }
    if (-not $sig -or $sig.Status -eq "HashMismatch" -or $sig.Status -eq "NotSigned") {
        throw "Authenticode signing failed for $FilePath (status=$($sig.Status))"
    }
    if (-not $sig.SignerCertificate -or $sig.SignerCertificate.Thumbprint -ne $certObj.Thumbprint) {
        throw "Authenticode signature thumbprint mismatch for $FilePath"
    }
    Write-Host "  Signed $(Split-Path -Leaf $FilePath) [Thumbprint: $($certObj.Thumbprint.Substring(0,12))..., Status: $($sig.Status)]" -ForegroundColor Green
}

function Write-Sha256File {
    param([string]$FilePath)
    $hash = (Get-FileHash -Path $FilePath -Algorithm SHA256).Hash.ToLowerInvariant()
    $name = Split-Path -Leaf $FilePath
    "$hash  $name" | Set-Content -Path "$FilePath.sha256" -Encoding ascii
    return $hash
}

function Get-UncommittedPackageFiles {
    # `git archive` exports one committed ref, so new files are left out of the
    # package and edited files go in with their old content, without a warning.
    $statusRaw = (@(& git status --porcelain=v1 -z --untracked-files=all) -join "")
    if ($LASTEXITCODE -ne 0) {
        throw "git status failed with exit code $LASTEXITCODE"
    }

    $pending = @()
    $entries = @($statusRaw -split ([char]0))
    for ($i = 0; $i -lt $entries.Count; $i++) {
        $entry = $entries[$i]
        if ($entry.Length -lt 4) { continue }
        $pending += $entry.Substring(3)
        # A rename or copy is followed by a second field holding the old path.
        if ($entry.Substring(0, 2) -match "[RC]") { $i++ }
    }
    if ($pending.Count -eq 0) {
        return @()
    }

    # Paths marked export-ignore never reach the archive even when committed,
    # so they are not missing from the package and must not block the build.
    $lookup = New-Object System.Collections.Generic.List[string]
    foreach ($path in $pending) {
        $current = $path
        while ($current.Length -gt 0) {
            if (-not $lookup.Contains($current)) { $lookup.Add($current) }
            $slash = $current.LastIndexOf("/")
            if ($slash -lt 0) { break }
            $current = $current.Substring(0, $slash)
        }
    }
    $exportIgnored = @{}
    # In batches: every path goes on the command line, which Windows limits.
    for ($from = 0; $from -lt $lookup.Count; $from += 100) {
        $batch = $lookup.GetRange($from, [Math]::Min(100, $lookup.Count - $from))
        $attrRaw = (@(& git check-attr -z export-ignore -- @batch) -join "")
        if ($LASTEXITCODE -ne 0) {
            throw "git check-attr failed with exit code $LASTEXITCODE"
        }
        $fields = $attrRaw -split ([char]0)
        for ($i = 0; $i + 2 -lt $fields.Count; $i += 3) {
            if ($fields[$i + 2] -eq "set" -or $fields[$i + 2] -eq "true") {
                $exportIgnored[$fields[$i]] = $true
            }
        }
    }

    $result = @()
    foreach ($path in $pending) {
        $current = $path
        $packaged = $true
        while ($true) {
            if ($exportIgnored.ContainsKey($current)) { $packaged = $false; break }
            $slash = $current.LastIndexOf("/")
            if ($slash -lt 0) { break }
            $current = $current.Substring(0, $slash)
        }
        if ($packaged) { $result += $path }
    }
    return $result
}

function Assert-NoUncommittedPackageFiles {
    param([string]$Ref, [string]$Commit)
    $headShort = (git rev-parse --short "HEAD^{commit}").Trim()
    if ($LASTEXITCODE -ne 0) {
        throw "Failed to resolve HEAD."
    }
    if ($headShort -ne $Commit) {
        return
    }
    $uncommitted = @(Get-UncommittedPackageFiles)
    if ($uncommitted.Count -gt 0) {
        throw "Ref '$Ref' is the checked-out HEAD commit, and git archive only exports committed content. These files differ from it, so the package would silently lack them or carry old versions: $($uncommitted -join ', '). Commit or remove them, then rebuild."
    }
}

Configure-MsvcEnv -Arch "x64"
$prevCargoTarget = $env:CARGO_TARGET_DIR
$prevRustFlags = $env:RUSTFLAGS
$prevCargoInc = $env:CARGO_INCREMENTAL
$env:CARGO_INCREMENTAL = "0"
$env:RUSTFLAGS = "-C target-cpu=x86-64"

$stageRoot = Join-Path $env:TEMP ("hearshape_pkg_" + [guid]::NewGuid().ToString("N"))
$stageApp = Join-Path $stageRoot "HearShape-$Version"
$cargoTargetBase = Join-Path $stageRoot "cargo_target"
$baseZip = Join-Path $stageRoot "git_ref.zip"
$portableZip = Join-Path $distDir "HearShape-$Version-portable.zip"
# The installer copies its payload over an existing install, so it keeps the flat layout of earlier versions.
$installerPayloadZip = Join-Path $stageRoot "installer_payload.zip"
# Release files that people do not need to run HearShape: build scripts, contributor docs, the site and the sources of the EXEs.
# start.bat is left out too: HearShape.exe is the one way to start a packaged HearShape.
$devOnlyNames = @(
    "build_exe_and_installer.ps1", "build_python_runtime.ps1", "build_release_zip.ps1",
    "CONTRIBUTING.md", "CODE_OF_CONDUCT.md", "docs", "rust", "start.bat"
)
New-Item -ItemType Directory -Path $stageRoot -Force | Out-Null

Add-Type -AssemblyName System.IO.Compression.FileSystem

try {
    Push-Location $repoRoot
    try {
        $commit = (git rev-parse --short "$Ref^{commit}").Trim()
        if ($LASTEXITCODE -ne 0 -or -not $commit) { throw "Failed to resolve Git ref '$Ref'" }
        Assert-NoUncommittedPackageFiles -Ref $Ref -Commit $commit
        git archive --format=zip --prefix="HearShape-$Version/" -o $baseZip $Ref
        if ($LASTEXITCODE -ne 0) { throw "git archive failed ($LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
    [System.IO.Compression.ZipFile]::ExtractToDirectory($baseZip, $stageRoot)

    $certBundle = $null
    if (-not $SkipSign) {
        Write-Host "[1/6] Preparing self-signed Authenticode certificate ..." -ForegroundColor Cyan
        $certBundle = Get-OrCreateSelfSignedCert -Subject $CertSubject
        $cerOut = Join-Path $distDir "HearShape-SelfSigned.cer"
        [System.IO.File]::WriteAllBytes(
            $cerOut,
            $certBundle.Cert.Export([System.Security.Cryptography.X509Certificates.X509ContentType]::Cert)
        )
        Write-Sha256File -FilePath $cerOut | Out-Null
    } else {
        Write-Host "[1/6] Skipping Authenticode signing (-SkipSign)" -ForegroundColor Yellow
    }

    Write-Host "[2/6] Building portable x86-64 native DSP DLL and HearShape.exe launcher from $Ref ($commit) ..." -ForegroundColor Cyan
    $rustDir = Join-Path $stageApp "rust"
    $env:CARGO_TARGET_DIR = Join-Path $cargoTargetBase "dsp"
    Push-Location $rustDir
    try {
        cargo build -p hearshape_ffi --release
        if ($LASTEXITCODE -ne 0) { throw "cargo build hearshape_ffi failed ($LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
    $dllBuilt = Join-Path $env:CARGO_TARGET_DIR "release\hearshape_native.dll"
    if (-not (Test-Path $dllBuilt)) { throw "Expected compiled DLL not found at $dllBuilt" }

    $launcherDir = Join-Path $stageApp "rust\launcher"
    $env:CARGO_TARGET_DIR = Join-Path $cargoTargetBase "launcher"
    Push-Location $launcherDir
    try {
        cargo build --release
        if ($LASTEXITCODE -ne 0) { throw "cargo build launcher failed ($LASTEXITCODE)" }
    } finally {
        Pop-Location
    }
    $launcherBuilt = Join-Path $env:CARGO_TARGET_DIR "release\HearShape.exe"
    $launcherDist = Join-Path $distDir "HearShape.exe"
    Copy-Item -Force $launcherBuilt $launcherDist
    if ($certBundle) { Sign-Binary -FilePath $launcherDist -CertBundle $certBundle }
    $launcherHash = Write-Sha256File -FilePath $launcherDist

    # Optional extra architecture builds when cross-targets are installed via rustup
    $extraBinaries = @()
    if ($BuildAllInstalledTargets) {
        $installedTargets = @(rustup target list --installed 2>$null)
        foreach ($pair in @(
            @{ Target = "i686-pc-windows-msvc"; Arch = "x86"; Suffix = "win32-x86" },
            @{ Target = "aarch64-pc-windows-msvc"; Arch = "arm64"; Suffix = "win-arm64" }
        )) {
            if ($installedTargets -contains $pair.Target) {
                Write-Host "  Building additional target: $($pair.Target) ..." -ForegroundColor Cyan
                Configure-MsvcEnv -Arch $pair.Arch
                $env:RUSTFLAGS = ""
                Push-Location $launcherDir
                try {
                    cargo build --release --target $pair.Target
                    if ($LASTEXITCODE -eq 0) {
                        $src = Join-Path $env:CARGO_TARGET_DIR "$($pair.Target)\release\HearShape.exe"
                        $dst = Join-Path $distDir "HearShape-$($pair.Suffix).exe"
                        Copy-Item -Force $src $dst
                        if ($certBundle) { Sign-Binary -FilePath $dst -CertBundle $certBundle }
                        Write-Sha256File -FilePath $dst | Out-Null
                        $extraBinaries += $dst
                    }
                } finally {
                    Pop-Location
                }
            }
        }
        Configure-MsvcEnv -Arch "x64"
        $env:RUSTFLAGS = "-C target-cpu=x86-64"
    }

    Write-Host "[3/6] Assembling the portable ZIP and the installer payload from $Ref ($commit) + signed HearShape.exe ..." -ForegroundColor Cyan
    if (Test-Path $portableZip) { Remove-Item -Force $portableZip }
    $stageNativeDir = Join-Path $stageApp "native"
    New-Item -ItemType Directory -Path $stageNativeDir -Force | Out-Null
    Copy-Item -Force $dllBuilt (Join-Path $stageNativeDir "hearshape_native.dll")
    if (-not $SkipPythonRuntime) {
        # A private Python with every dependency: the app then starts without a system Python or a network.
        Write-Host "  Bundling the Python runtime into python\ ..." -ForegroundColor Cyan
        & (Join-Path $stageApp "build_python_runtime.ps1") -AppDir $stageApp
    }
    $archNote = @"
HearShape $Version — Windows 10 / 11 Architecture Support
========================================================
- Windows 10 / 11 x64 (AMD64, target platform; no clean-machine acceptance test yet): Native HearShape.exe + portable x86-64 Rust DSP DLL (native/hearshape_native.dll, no AVX-512).
- The python folder is a private x64 Python with every required package. HearShape.exe uses it, so no separate Python install and no network are needed to start.
- Windows 11 ARM64 / Windows 10-11 x86 (unverified on hardware): pure-NumPy DSP fallback is implemented in native_dsp.py (or architecture-specific DLL when built).

Code Signing Notice:
HearShape.exe and HearShape-$Version-Setup.exe are signed with a self-signed certificate (CN=HearShape Self-Signed (SSSox)).
Verify SHA-256 checksums before running.
"@
    $archNote | Set-Content -Path (Join-Path $stageApp "WINDOWS_ARCH_SUPPORT.txt") -Encoding utf8

    # Portable: HearShape.exe alone at the top, so that a downloaded and extracted folder has one thing to start.
    # Installer: the same files flat, as earlier installs have them (their settings live beside app.py).
    $portableTop = Join-Path $stageRoot "portable\HearShape-$Version"
    $flatTop = Join-Path $stageRoot "flat\HearShape-$Version"
    foreach ($dir in @((Join-Path $portableTop "app"), $flatTop)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        Get-ChildItem -LiteralPath $stageApp -Force |
            Where-Object { $devOnlyNames -notcontains $_.Name } |
            Copy-Item -Destination $dir -Recurse -Force
    }
    Copy-Item -Force $launcherDist (Join-Path $portableTop "HearShape.exe")
    Copy-Item -Force $launcherDist (Join-Path $flatTop "HearShape.exe")
    [System.IO.Compression.ZipFile]::CreateFromDirectory($portableTop, $portableZip, [System.IO.Compression.CompressionLevel]::Optimal, $true)
    [System.IO.Compression.ZipFile]::CreateFromDirectory($flatTop, $installerPayloadZip, [System.IO.Compression.CompressionLevel]::Optimal, $true)

    $appFiles = @("native/hearshape_native.dll", "app.py", "requirements-lock.txt", "VERSION", "legacy_names.py", "static/i18n-phrases.js", "static/hearshape-icon.png", "LICENSE", "THIRD_PARTY_NOTICES.md")
    if (-not $SkipPythonRuntime) { $appFiles += "python/python.exe" }
    foreach ($check in @(
        @{ Zip = $portableZip; AppPrefix = "HearShape-$Version/app/"; Label = "Portable ZIP" },
        @{ Zip = $installerPayloadZip; AppPrefix = "HearShape-$Version/"; Label = "Installer payload" }
    )) {
        $archive = [System.IO.Compression.ZipFile]::OpenRead($check.Zip)
        try {
            $entries = @($archive.Entries | ForEach-Object { $_.FullName -replace '\\', '/' })
        } finally {
            $archive.Dispose()
        }
        foreach ($req in @("HearShape-$Version/HearShape.exe") + @($appFiles | ForEach-Object { $check.AppPrefix + $_ })) {
            if ($entries -notcontains $req) {
                throw "$($check.Label) is missing $req"
            }
        }
        # Third-party packages under python/ ship their own tests folders; the rule is about this project's files.
        $bad = @($entries | Where-Object { $_ -notlike "$($check.AppPrefix)python/*" } | Where-Object { $_ -match '/tests/|/test_[^/]+\.(py|cjs|js)$|/\.github/|/rust/|/docs/|/build_[^/]+\.ps1$|/start\.bat$|/(?:Local-Docs|Private-Docs)/|/(?:FEATURES|ROADMAP|CHANGELOG)\.md$|PRE_RELEASE_CHECKLIST\.md$|PROVENANCE_AUDIT\.md$|PROJECT_STATUS\.md$' })
        if ($bad.Count -gt 0) {
            throw "$($check.Label) contains files people do not need: $($bad -join ', ')"
        }
    }
    # The top of the portable folder holds HearShape.exe and the app folder, nothing else.
    $portableTopNames = @(Get-ChildItem -LiteralPath $portableTop -Force | ForEach-Object { $_.Name } | Sort-Object)
    if (($portableTopNames -join ",") -ne "app,HearShape.exe") {
        throw "Portable ZIP top folder must hold only HearShape.exe and app, found: $($portableTopNames -join ', ')"
    }
    $zipHash = Write-Sha256File -FilePath $portableZip

    Write-Host "[4/6] Building self-contained Windows Setup installer EXE from $Ref ($commit) ..." -ForegroundColor Cyan
    $installerDir = Join-Path $stageApp "rust\installer"
    $env:CARGO_TARGET_DIR = Join-Path $cargoTargetBase "installer"
    $env:HEARSHAPE_EMBED_ZIP = $installerPayloadZip
    Push-Location $installerDir
    try {
        cargo build --release
        if ($LASTEXITCODE -ne 0) { throw "cargo build installer failed ($LASTEXITCODE)" }
    } finally {
        Remove-Item Env:\HEARSHAPE_EMBED_ZIP -ErrorAction SilentlyContinue
        Pop-Location
    }
    $installerBuilt = Join-Path $env:CARGO_TARGET_DIR "release\HearShape-Setup.exe"
    $installerDist = Join-Path $distDir "HearShape-$Version-Setup.exe"
    Copy-Item -Force $installerBuilt $installerDist

    Write-Host "[5/6] Signing installer EXE and computing SHA-256 checksums ..." -ForegroundColor Cyan
    if ($certBundle) { Sign-Binary -FilePath $installerDist -CertBundle $certBundle }
    $installerHash = Write-Sha256File -FilePath $installerDist

    Write-Host "[6/6] Verifying artifacts ..." -ForegroundColor Cyan
    $lSize = [Math]::Round((Get-Item $launcherDist).Length / 1KB, 1)
    $zSize = [Math]::Round((Get-Item $portableZip).Length / 1KB, 1)
    $iSize = [Math]::Round((Get-Item $installerDist).Length / 1KB, 1)

    Write-Host "Build complete (ref $Ref @ $commit):" -ForegroundColor Green
    Write-Host "  Launcher EXE:  $launcherDist ($lSize KB) SHA-256: $launcherHash"
    Write-Host "  Portable ZIP:  $portableZip ($zSize KB) SHA-256: $zipHash"
    Write-Host "  Installer EXE: $installerDist ($iSize KB) SHA-256: $installerHash"
    if ($extraBinaries.Count -gt 0) {
        Write-Host "  Extra arch binaries: $($extraBinaries -join ', ')"
    }
} finally {
    if ($null -eq $prevCargoTarget) { Remove-Item Env:\CARGO_TARGET_DIR -ErrorAction SilentlyContinue } else { $env:CARGO_TARGET_DIR = $prevCargoTarget }
    if ($null -eq $prevRustFlags) { Remove-Item Env:\RUSTFLAGS -ErrorAction SilentlyContinue } else { $env:RUSTFLAGS = $prevRustFlags }
    if ($null -eq $prevCargoInc) { Remove-Item Env:\CARGO_INCREMENTAL -ErrorAction SilentlyContinue } else { $env:CARGO_INCREMENTAL = $prevCargoInc }
    if (Test-Path $stageRoot) { Remove-Item -Recurse -Force $stageRoot -ErrorAction SilentlyContinue }
}
