<#
.SYNOPSIS
Prepare lossless PNG copies of a completed capture, copy to Box, and verify.
.EXAMPLE
.\scripts\import-capture.ps1 -Source 'D:\archive\box1-folder1'
.EXAMPLE
.\scripts\import-capture.ps1 -Source 'D:\archive\box1-folder2' -DryRun
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Source,
    [string]$DestinationRoot = 'box:archive',
    [string]$RclonePath,
    [string]$ConfigPath,
    [string]$StagingRoot = (Join-Path $PSScriptRoot '..\local\import-staging'),
    [string]$PythonPath = 'python',
    [ValidateRange(1, 32)]
    [int]$CompressionWorkers = 8,
    [ValidateRange(1, 9)]
    [int]$CompressionLevel = 6,
    [string]$LogDirectory = (Join-Path $PSScriptRoot '..\local\import-logs'),
    [switch]$DryRun
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
# Handle native exit codes ourselves, including in PowerShell profiles that opt in.
$PSNativeCommandUseErrorActionPreference = $false

if (-not $RclonePath) {
    $command = Get-Command rclone -ErrorAction SilentlyContinue
    if ($command) { $RclonePath = $command.Source }
    else {
        $bundled = @(Get-ChildItem -Path (Join-Path $PSScriptRoot '..\local\tools\rclone') -Filter rclone.exe -Recurse -ErrorAction SilentlyContinue)
        if ($bundled.Count -eq 1) { $RclonePath = $bundled[0].FullName }
    }
}
if (-not $RclonePath -or -not (Test-Path -LiteralPath $RclonePath -PathType Leaf)) {
    throw 'Install rclone (https://rclone.org/downloads/) or pass -RclonePath pointing to rclone.exe.'
}
$sourceDirectory = Get-Item -LiteralPath $Source
if (-not $sourceDirectory.PSIsContainer -or -not $sourceDirectory.Parent) {
    throw 'Source must be a capture folder, not a file or drive root.'
}
$sourcePath = $sourceDirectory.FullName
if ($DestinationRoot -notmatch '^[A-Za-z0-9_][A-Za-z0-9_. -]*:' -or $DestinationRoot -match '^[A-Za-z]:') {
    throw 'DestinationRoot must be an rclone remote, such as box:archive.'
}
# Avoid silently skipping links or traversing outside the selected capture.
$entries = @(Get-ChildItem -LiteralPath $sourcePath -Force -Recurse)
if (@($sourceDirectory) + $entries | Where-Object { $_.Attributes -band [IO.FileAttributes]::ReparsePoint }) {
    throw 'Source contains a symbolic link or junction. Resolve its archival representation before importing.'
}
$files = @($entries | Where-Object { -not $_.PSIsContainer })
if ($files.Count -eq 0) { throw 'Source contains no files.' }
foreach ($sessionFile in @($files | Where-Object { $_.Name -eq 'session.json' })) {
    $session = Get-Content -LiteralPath $sessionFile.FullName -Raw | ConvertFrom-Json
    if (-not $session.PSObject.Properties['ended_at'] -or -not $session.ended_at) {
        throw "Session is not stopped: $($sessionFile.FullName)"
    }
    if ($session.PSObject.Properties['outcome'] -and $session.outcome -ne 'complete') {
        Write-Warning "Capture outcome is '$($session.outcome)'; preserving all captured content in the upload copies."
    }
}

$common = @()
if ($ConfigPath) { $common += @('--config', (Get-Item -LiteralPath $ConfigPath).FullName) }
$remotes = @(& $RclonePath listremotes @common)
if ($LASTEXITCODE -ne 0) { throw 'Could not read rclone remotes.' }
$remote = ($DestinationRoot -split ':', 2)[0] + ':'
if ($remotes -notcontains $remote) {
    throw "Remote '$remote' is not configured. Run: & '$RclonePath' config --config <your-config-file> (create a Box remote named box). Then rerun with -ConfigPath <your-config-file>."
}
$destination = $DestinationRoot.TrimEnd('/')
if (-not $destination.EndsWith(':')) { $destination += '/' }
$destination += $sourceDirectory.Name
New-Item -ItemType Directory -Path $LogDirectory -Force | Out-Null
$logPath = Join-Path (Get-Item -LiteralPath $LogDirectory).FullName ('import-' + (Get-Date -Format 'yyyyMMddTHHmmssfff') + '-' + [guid]::NewGuid().ToString('N') + '.log')
$common += @('--log-file', $logPath, '--log-level', 'INFO', '--stats', '30s')
$totalBytes = ($files | Measure-Object -Property Length -Sum).Sum
Write-Host "Source: $sourcePath"
Write-Host "Destination: $destination"
Write-Host "Files: $($files.Count); bytes: $totalBytes"
Write-Host "Log: $logPath"

$originalSource = $sourcePath
$stagePath = Join-Path $StagingRoot $sourceDirectory.Name
$prepareScript = Join-Path $PSScriptRoot 'prepare-capture.py'
Write-Host "Preparing lossless copies in $stagePath (originals remain unchanged)."
& $PythonPath $prepareScript --source $originalSource --stage $stagePath --workers $CompressionWorkers --level $CompressionLevel
if ($LASTEXITCODE -ne 0) { throw 'Lossless copy preparation failed; nothing uploaded.' }
$sourcePath = (Get-Item -LiteralPath $stagePath).FullName
$files = @(Get-ChildItem -LiteralPath $sourcePath -Recurse -File -Force)
$totalBytes = ($files | Measure-Object -Property Length -Sum).Sum
Write-Host "Upload copies: $($files.Count) files; $totalBytes bytes (including provenance manifest)."

# Account for files already uploaded when retrying an interrupted import.
$usageJson = & $RclonePath about $remote --json @common
if ($LASTEXITCODE -eq 0) {
    $usage = $usageJson | ConvertFrom-Json
    if ($usage.PSObject.Properties['free']) {
        $listingJson = & $RclonePath lsjson $destination --recursive --files-only @common
        $listingExit = $LASTEXITCODE
        $existing = [System.Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        if ($listingExit -eq 0) {
            foreach ($entry in @($listingJson | ConvertFrom-Json)) { [void]$existing.Add($entry.Path) }
        }
        elseif ($listingExit -ne 3) { throw "Could not inspect destination (exit $listingExit). See $logPath." }
        [long]$requiredBytes = 0
        foreach ($file in $files) {
            $relative = $file.FullName.Substring($sourcePath.TrimEnd('\').Length + 1).Replace('\', '/')
            if (-not $existing.Contains($relative)) { $requiredBytes += $file.Length }
        }
        if ($requiredBytes -gt [long]$usage.free) {
            $message = "Insufficient destination space: $requiredBytes bytes required, $($usage.free) bytes free (short by $($requiredBytes - [long]$usage.free) bytes). No capture files uploaded."
            Add-Content -LiteralPath $logPath -Value $message
            throw $message
        }
    }
}
else { Write-Warning 'Destination does not report free space; continuing without a capacity check.' }

# Copy adds missing files; immutable prevents replacement of a conflicting original.
# Checksums ensure matching files are skipped by content, not timestamps alone.
$copyOptions = @('--checksum', '--immutable', '--create-empty-src-dirs', '--transfers', '4', '--retries', '5', '--low-level-retries', '10')
if ($DryRun) { $copyOptions += '--dry-run' }
& $RclonePath copy $sourcePath $destination @copyOptions @common
if ($LASTEXITCODE -ne 0) { throw "Copy failed (exit $LASTEXITCODE). See $logPath. Rerun the same command to retry." }
if ($DryRun) {
    Write-Host 'Dry run finished. No capture files were uploaded; verification was not run.'
    return
}
& $RclonePath check $sourcePath $destination --one-way @common
if ($LASTEXITCODE -ne 0) { throw "Verification failed (exit $LASTEXITCODE). See $logPath. Import is not verified." }
& $PythonPath $prepareScript --source $originalSource --stage $sourcePath --verify-source
if ($LASTEXITCODE -ne 0) { throw 'Remote comparison passed, but the final source/copy integrity check failed; review before treating this as a completed backup.' }
Write-Host "Verified import: $destination ($($files.Count) files, $totalBytes bytes)."
