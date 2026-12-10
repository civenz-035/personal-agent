# Start the Personal Agent Runtime on Windows PowerShell.
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (Test-Path ".env") {
    Get-Content ".env" | ForEach-Object {
        if ($_ -match '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)\s*$') {
            $name = $matches[1]
            $value = $matches[2].Trim().Trim('"').Trim("'")
            [Environment]::SetEnvironmentVariable($name, $value, "Process")
        }
    }
}

$hostAddress = if ($env:APP_HOST) { $env:APP_HOST } else { "127.0.0.1" }
$port = if ($env:APP_PORT) { $env:APP_PORT } else { "8000" }

Write-Host "Personal Agent Runtime -> http://${hostAddress}:${port}/ui/"
python -m uvicorn app.main:app --host $hostAddress --port $port --reload
