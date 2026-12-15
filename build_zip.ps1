# Shared by the build scripts. ZipFile.CreateFromDirectory in Windows PowerShell 5.1 writes entry names
# with backslashes: Explorer copes, but other unpackers put every file into one folder.
function New-ZipFromDirectory {
    param(
        [Parameter(Mandatory)][string]$SourceDir,
        [Parameter(Mandatory)][string]$ZipPath
    )
    Add-Type -AssemblyName System.IO.Compression, System.IO.Compression.FileSystem
    $src = (Resolve-Path -LiteralPath $SourceDir).ProviderPath.TrimEnd('\')
    # Entries start with the folder's own name, like CreateFromDirectory(..., includeBaseDirectory: $true).
    $cut = (Split-Path -Parent $src).TrimEnd('\').Length + 1
    if (Test-Path -LiteralPath $ZipPath) { Remove-Item -LiteralPath $ZipPath -Force }
    $zip = [System.IO.Compression.ZipFile]::Open($ZipPath, [System.IO.Compression.ZipArchiveMode]::Create)
    try {
        Get-ChildItem -LiteralPath $src -Recurse -Force -File | ForEach-Object {
            $name = $_.FullName.Substring($cut) -replace '\\', '/'
            [void][System.IO.Compression.ZipFileExtensions]::CreateEntryFromFile($zip, $_.FullName, $name, [System.IO.Compression.CompressionLevel]::Optimal)
        }
    } finally {
        $zip.Dispose()
    }
}
