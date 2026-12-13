<#
.SYNOPSIS
    Build a clean, reproducible HearShape release ZIP from a single Git ref (tag/commit/HEAD) — compiling native/hearshape_native.dll directly from that exported ref — and compute its SHA-256 checksum.
.DESCRIPTION
    1. Exports the exact Git ref via `git archive` (respecting .gitattributes export-ignore so tests/ and .github/ are excluded).
    2. Compiles portable x86-64 baseline native/hearshape_native.dll strictly from the exported `$Ref` tree's rust/ folder
       (using an external CARGO_TARGET_DIR so zero build artifacts enter the archive, and zero files from the working tree can mix in).
    3. Stages the compiled native/hearshape_native.dll into the archive, verifies every mandatory file is present
       and zero tests, private working docs, secrets, logs, caches, models, or user audio leaked in.
    4. Writes the ZIP and its SHA-256 checksum file in dist/.
#>
param(
    [string]$Version = "",
    [string]$Ref = "HEAD"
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

$zipName = "HearShape-$Version-source.zip"
$zipPath = Join-Path $distDir $zipName
$shaPath = "$zipPath.sha256"

$stageRoot = Join-Path $env:TEMP ("hearshape_zip_" + [guid]::NewGuid().ToString("N"))
$prefix = "HearShape-$Version/"
$stageApp = Join-Path $stageRoot "HearShape-$Version"
$cargoTargetDir = Join-Path $stageRoot "cargo_target"

function Configure-MsvcEnv {
    $existingLink = Get-Command link.exe -ErrorAction SilentlyContinue
    if ($existingLink -and $existingLink.Source -match "\\Hostx64\\x64\\link\.exe$" -and $env:LIB) {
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
            if (Test-Path $candidateLib) { $vcLib = $candidateLib }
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
    if ($vcBin) { $env:PATH = "$vcBin;$env:PATH" }
    $libParts = @($vcLib, $sdkUm, $sdkUcrt) | Where-Object { $_ }
    if ($libParts.Count -gt 0) {
        $joined = $libParts -join ";"
        $env:LIB = if ($env:LIB) { "$joined;$env:LIB" } else { $joined }
    }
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

Push-Location $repoRoot
$prevCargoTarget = $env:CARGO_TARGET_DIR
$prevRustFlags = $env:RUSTFLAGS
$prevCargoInc = $env:CARGO_INCREMENTAL
try {
    $commit = (git rev-parse --short "$Ref^{commit}").Trim()
    if ($LASTEXITCODE -ne 0 -or -not $commit) {
        throw "Failed to resolve Git ref '$Ref'."
    }
    Assert-NoUncommittedPackageFiles -Ref $Ref -Commit $commit

    if (Test-Path $zipPath) { Remove-Item -Force $zipPath }
    New-Item -ItemType Directory -Path $stageRoot -Force | Out-Null
    $rawArchive = Join-Path $stageRoot "git_export.zip"

    Write-Host "[1/4] Exporting clean git archive from $Ref ($commit) ..."
    git archive --format=zip --prefix=$prefix -o $rawArchive $Ref
    if ($LASTEXITCODE -ne 0) {
        throw "git archive failed with exit code $LASTEXITCODE"
    }

    Add-Type -AssemblyName System.IO.Compression.FileSystem
    [System.IO.Compression.ZipFile]::ExtractToDirectory($rawArchive, $stageRoot)

    Write-Host "[2/4] Building portable x86-64 native/hearshape_native.dll from exported $Ref ($commit) ..."
    Configure-MsvcEnv
    $env:CARGO_INCREMENTAL = "0"
    $env:RUSTFLAGS = "-C target-cpu=x86-64"
    $env:CARGO_TARGET_DIR = $cargoTargetDir
    $exportedRustDir = Join-Path $stageApp "rust"
    Push-Location $exportedRustDir
    try {
        cargo build -p hearshape_ffi --release
        if ($LASTEXITCODE -ne 0) {
            throw "cargo build hearshape_ffi from $Ref failed with exit code $LASTEXITCODE"
        }
    } finally {
        Pop-Location
    }

    $builtDll = Join-Path $cargoTargetDir "release\hearshape_native.dll"
    if (-not (Test-Path $builtDll)) {
        throw "Expected compiled DLL not found at $builtDll"
    }
    $stageNativeDir = Join-Path $stageApp "native"
    New-Item -ItemType Directory -Path $stageNativeDir -Force | Out-Null
    Copy-Item -Force $builtDll (Join-Path $stageNativeDir "hearshape_native.dll")

    # Rewrite GitHub Pages root links inside the ZIP's offline landing pages so they resolve to ../ files cleanly
    foreach ($page in Get-ChildItem -Path (Join-Path $stageApp "docs") -Filter *.html) {
        $stagedPage = $page.FullName
        $html = Get-Content -Path $stagedPage -Raw -Encoding UTF8
        $linkRewrites = @{
            'href="./README.md"'              = 'href="../README.md"'
            'href="./PRIVACY.md"'             = 'href="../PRIVACY.md"'
            'href="./SECURITY.md"'            = 'href="../SECURITY.md"'
            'href="./THIRD_PARTY_NOTICES.md"' = 'href="../THIRD_PARTY_NOTICES.md"'
            'href="./LICENSE.txt"'            = 'href="../LICENSE"'
        }
        foreach ($kv in $linkRewrites.GetEnumerator()) {
            $html = $html.Replace($kv.Key, $kv.Value)
        }
        [System.IO.File]::WriteAllText($stagedPage, $html, (New-Object System.Text.UTF8Encoding($false)))

        # Verify every local link and image of the staged page resolves to an existing file in the ZIP
        foreach ($m in [regex]::Matches($html, '\s(?:href|src)="([^"]+)"')) {
            $target = $m.Groups[1].Value
            if ($target -match '^(#|https?://|mailto:|data:)') { continue }
            $resolved = [System.IO.Path]::GetFullPath((Join-Path $page.DirectoryName $target))
            if (-not (Test-Path $resolved)) {
                throw "Broken offline link in staged docs/$($page.Name): '$target' -> '$resolved'"
            }
        }
    }

    [System.IO.Compression.ZipFile]::CreateFromDirectory(
        $stageApp,
        $zipPath,
        [System.IO.Compression.CompressionLevel]::Optimal,
        $true
    )

    Write-Host "[3/4] Verifying archive contents ..."
    $archive = [System.IO.Compression.ZipFile]::OpenRead($zipPath)
    try {
        $entries = @($archive.Entries | ForEach-Object { $_.FullName -replace '\\', '/' })
    } finally {
        $archive.Dispose()
    }

    $required = @(
        "start.bat",
        "requirements.txt",
        "requirements-lock.txt",
        "VERSION",
        "app.py",
        "legacy_names.py",
        "static/index.html",
        "static/overlay.html",
        "static/i18n.js",
        "static/i18n-phrases.js",
        "static/hearshape-icon.png",
        "static/wizard.js",
        "native/hearshape_native.dll",
        "docs/index.html",
        "docs/index.ru.html",
        "docs/QUICKSTART.ko.md",
        "docs/QUICKSTART.ja.md",
        "docs/QUICKSTART.zh-Hans.md",
        "README.ru.md",
        "build_exe_and_installer.ps1",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "SECURITY.md",
        "PRIVACY.md",
        "README.md",
        "CONTRIBUTING.md",
        ".env.example"
    )
    $missing = @()
    foreach ($req in $required) {
        if ($entries -notcontains ($prefix + $req)) {
            $missing += $req
        }
    }
    if ($missing.Count -gt 0) {
        throw "Release ZIP is missing required files: $($missing -join ', ')"
    }

    $forbiddenPatterns = @(
        '/tests/',
        '/test_[^/]+\.(py|cjs|js)$',
        '/benchmark\.py$',
        '/\.github/',
        '/\.gitignore$',
        '/\.gitattributes$',
        '/(?:Local-Docs|Private-Docs)/',
        '/(?:FEATURES|ROADMAP|CHANGELOG)\.md$',
        'PRE_RELEASE_CHECKLIST\.md$',
        'PROVENANCE_AUDIT\.md$',
        'PROJECT_STATUS\.md$',
        '/\.env$',
        '/\.env\.local$',
        '/logs/',
        '/\.hearshape_cache/',
        '/models/',
        '/library/',
        '/\.venv/',
        '/rust/target/',
        '/history_archive\.json$',
        '/app_prefs\.json$',
        '/visualizer\.json$',
        '/widget_state\.json$',
        '/collections\.json$',
        '\.(wav|mp3|flac|m4a|ogg|opus)$'
    )
    $leaked = @()
    foreach ($entry in $entries) {
        foreach ($pat in $forbiddenPatterns) {
            if ($entry -match $pat) {
                $leaked += $entry
                break
            }
        }
    }
    if ($leaked.Count -gt 0) {
        throw "Release ZIP contains forbidden/personal/test files: $($leaked -join ', ')"
    }

    Write-Host "[4/4] Computing SHA-256 checksum ..."
    $hash = (Get-FileHash -Path $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
    "$hash  $zipName" | Set-Content -Path $shaPath -Encoding ascii

    $sizeKb = [Math]::Round((Get-Item $zipPath).Length / 1KB, 1)
    Write-Host "Release archive ready:"
    Write-Host "  ZIP:     $zipPath ($sizeKb KB, $($entries.Count) entries, ref $Ref @ $commit)"
    Write-Host "  SHA-256: $hash"
    Write-Host "  File:    $shaPath"
} finally {
    if ($null -eq $prevCargoTarget) { Remove-Item Env:\CARGO_TARGET_DIR -ErrorAction SilentlyContinue } else { $env:CARGO_TARGET_DIR = $prevCargoTarget }
    if ($null -eq $prevRustFlags) { Remove-Item Env:\RUSTFLAGS -ErrorAction SilentlyContinue } else { $env:RUSTFLAGS = $prevRustFlags }
    if ($null -eq $prevCargoInc) { Remove-Item Env:\CARGO_INCREMENTAL -ErrorAction SilentlyContinue } else { $env:CARGO_INCREMENTAL = $prevCargoInc }
    Pop-Location
    if (Test-Path $stageRoot) { Remove-Item -Recurse -Force $stageRoot -ErrorAction SilentlyContinue }
}
