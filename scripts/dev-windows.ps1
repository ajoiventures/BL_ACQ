param(
    [ValidateRange(1024, 65535)][int]$Port = 3000,
    [string]$Python = 'python',
    [switch]$Retained,
    [switch]$Check
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$pythonExe = (Get-Command $Python -CommandType Application).Source
$nodeExe = (Get-Command node -CommandType Application).Source
$next = Join-Path $root 'node_modules/next/dist/bin/next'
if (!(Test-Path -LiteralPath $next -PathType Leaf)) {
    throw 'Install frontend dependencies with npm ci before starting Black River.'
}
if ($Port -eq 8000) { throw 'Port 8000 is reserved for the API.' }
foreach ($portToCheck in 8000, $Port) {
    $probe = [Net.Sockets.TcpClient]::new()
    try {
        $probe.Connect('127.0.0.1', $portToCheck)
        throw "Port $portToCheck is already in use."
    } catch [Net.Sockets.SocketException] {
        if ($_.Exception.SocketErrorCode -ne 'ConnectionRefused') { throw }
    } finally {
        $probe.Dispose()
    }
}

$demoToken = [Convert]::ToHexString([Security.Cryptography.RandomNumberGenerator]::GetBytes(32))
$null = New-Item -ItemType Directory -Path (Join-Path $root 'data') -Force
$databaseName = if ($Retained) { 'acquisition-mvp.db' } else { 'demo.db' }
$database = Join-Path $root "data/$databaseName"
$sampleMode = if ($Retained) { '0' } else { '1' }
$jobs = @()
function Wait-Ready($Job, $Url) {
    $deadline = [DateTime]::UtcNow.AddSeconds(60)
    do {
        if ($Job.State -in 'Failed', 'Completed', 'Stopped') {
            throw "Black River stopped before it was ready."
        }
        try {
            $health = Invoke-RestMethod -Uri $Url -TimeoutSec 2
            if ($health.status -eq 'ready') { return }
        } catch {
            Start-Sleep -Milliseconds 200
        }
    } while ([DateTime]::UtcNow -lt $deadline)
    throw "Black River did not become ready at $Url."
}

try {
    $api = Start-Job -WorkingDirectory $root -ArgumentList $pythonExe, $database, $demoToken, $sampleMode -ScriptBlock {
        param($exe, $db, $token, $mode)
        $env:BR_SAMPLE_MODE = $mode
        $env:BR_DB = $db
        $env:BR_FOUNDER_TOKEN = $token
        & $exe -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
    }
    $jobs += $api
    Wait-Ready $api 'http://127.0.0.1:8000/api/ready'

    $web = Start-Job -WorkingDirectory $root -ArgumentList $nodeExe, $next, $Port, $demoToken -ScriptBlock {
        param($exe, $entry, $localPort, $token)
        $env:BR_PROXY_AUTH_MODE = 'local-founder'
        $env:BR_FOUNDER_TOKEN = $token
        & $exe $entry dev --hostname 127.0.0.1 --port $localPort
    }
    $jobs += $web
    Wait-Ready $web "http://127.0.0.1:$Port/api/ready"
    Write-Host "Black River Acquisition Control is ready at http://127.0.0.1:$Port/acquisition"
    if (!$Check) {
        Write-Host 'Press Ctrl+C to stop both servers.'
        Wait-Job -Job $jobs -Any | Out-Null
    }
} finally {
    foreach ($job in $jobs) {
        Stop-Job -Job $job -ErrorAction SilentlyContinue
        Receive-Job -Job $job -ErrorAction Continue
        Remove-Job -Job $job -Force
    }
}
