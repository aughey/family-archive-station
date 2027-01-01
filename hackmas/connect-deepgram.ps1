param(
    [Parameter(Mandatory = $true)][string]$KeyFile,
    [string]$Org = 'personal'
)
$ErrorActionPreference = 'Stop'
# The provider key travels over stdin, never command arguments or a temporary file.
$keyPath = (Resolve-Path -LiteralPath $KeyFile).Path
$providerKey = [IO.File]::ReadAllText($keyPath).Trim()
if ($providerKey.Length -lt 20 -or $providerKey -match '\s') {
    throw 'The key file must contain only the Deepgram API key.'
}
$body = @{
    provider = 'deepgram'
    api_key = $providerKey
    access_policy = @{
        allow_all = $false
        name_prefix = 'archive-analyst'
        sprite_labels = @('project:hackmas-archive')
        allowed_endpoints = @('/v1/listen')
    }
} | ConvertTo-Json -Depth 5 -Compress
try {
    $response = $body | & fly sprites api -o $Org /v1/oauth/connections/api_key -X POST -H 'Content-Type: application/json' --data-binary '@-' 2>&1
    if ($LASTEXITCODE -ne 0) {
        throw 'Fly rejected connector setup. No key contents have been printed. Check the account, provider availability and key permissions.'
    }
    $responseText = $response -join "`n"
    $jsonStart = $responseText.IndexOf('{')
    if ($jsonStart -lt 0) { throw 'Fly returned no connector JSON.' }
    $result = $responseText.Substring($jsonStart) | ConvertFrom-Json
    $connection = $result.connection
    if (-not $connection.id) { throw 'Fly returned no connector ID.' }
    [pscustomobject]@{
        Id = $connection.id
        Provider = $connection.provider
        AccessPolicy = $connection.access_policy
        GatewayUrl = "https://api.sprites.dev/v1/gateway/deepgram/$($connection.id)"
    }
} finally {
    $providerKey = $null
    $body = $null
    $response = $null
    $responseText = $null
}
