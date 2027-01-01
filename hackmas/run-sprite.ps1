param(
    [string]$RemoteSession = '/home/sprite/archive-analyst/demo',
    [string]$RunName = ('run-' + (Get-Date -Format 'yyyyMMddTHHmmss')),
    [switch]$Transcribe,
    [switch]$Brief,
    [ValidateRange(1, 100)][int]$MaxFiles = 3,
    [ValidateRange(0.01, 60)][double]$MaxMinutes = 5
)
$ErrorActionPreference = 'Stop'
if ($RunName -notmatch '^[a-zA-Z0-9][a-zA-Z0-9_-]*$') {
    throw 'RunName must contain only letters, digits, underscores and hyphens.'
}
$repo = Split-Path -Parent $PSScriptRoot
$statePath = Join-Path $repo 'local\hackmas\connection.json'
$connection = Get-Content -LiteralPath $statePath -Raw | ConvertFrom-Json
$remoteOutput = "/home/sprite/archive-analyst/results/$RunName"
$localOutput = Join-Path $repo "local\hackmas\$RunName"
if (Test-Path -LiteralPath $localOutput) { throw 'Local result directory already exists; choose a new RunName.' }
$flyArgs = @('sprites', 'exec', '-o', $connection.org, '-s', $connection.sprite,
    '--timeout', '15m', '-e', "DEEPGRAM_GATEWAY_URL=$($connection.deepgram_gateway_url)",
    '--', 'python3', '/home/sprite/archive-analyst/agent.py', $RemoteSession,
    '--output', $remoteOutput, '--max-files', "$MaxFiles", '--max-minutes',
    $MaxMinutes.ToString([Globalization.CultureInfo]::InvariantCulture))
if ($Transcribe) { $flyArgs += '--transcribe' }
if ($Brief) { $flyArgs += '--brief' }
& fly @flyArgs
$analysisExit = $LASTEXITCODE
# Preserve partial reports as well, if transcription or the optional brief failed.
& fly sprites file pull -o $connection.org -s $connection.sprite -r $remoteOutput $localOutput
$pullExit = $LASTEXITCODE
if ($analysisExit -ne 0) { throw "Analysis exited with $analysisExit. Inspect any downloaded partial report in $localOutput" }
if ($pullExit -ne 0) { throw "Analysis completed, but downloading results failed. Results remain at $remoteOutput" }
Write-Output "Results: $localOutput"
