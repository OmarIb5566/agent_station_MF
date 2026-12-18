# Starts Ollama (if needed), ComfyUI (if enabled), the station server, and opens the dashboard.
$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
Set-Location $Root
if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) { Write-Host "Run setup.bat first."; Read-Host; exit 1 }
if (Test-Path "$env:LOCALAPPDATA\Programs\Ollama") { $env:Path += ";$env:LOCALAPPDATA\Programs\Ollama" }
$env:OLLAMA_MODELS = "$Root\ollama-models"

function Up($url) { try { Invoke-RestMethod $url -TimeoutSec 3 | Out-Null; $true } catch { $false } }

if (-not (Up "http://127.0.0.1:11434/api/tags")) {
    Write-Host "Starting Ollama..."
    Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden
    for ($i = 0; $i -lt 15 -and -not (Up "http://127.0.0.1:11434/api/tags"); $i++) { Start-Sleep 2 }
}

$comfy = $null
$settings = if (Test-Path "$Root\data\settings.json") { Get-Content "$Root\data\settings.json" -Raw | ConvertFrom-Json } else { $null }
if ($settings -and $settings.comfy_enabled -and (Test-Path "$Root\ComfyUI\main.py") -and -not (Up "http://127.0.0.1:8188/system_stats")) {
    Write-Host "Starting ComfyUI on 127.0.0.1:8188 (log: data\comfy.log)..."
    $comfy = Start-Process -FilePath "$Root\ComfyUI\.venv\Scripts\python.exe" `
        -ArgumentList "main.py", "--listen", "127.0.0.1", "--port", "8188" `
        -WorkingDirectory "$Root\ComfyUI" -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput "$Root\data\comfy.log" -RedirectStandardError "$Root\data\comfy.err.log"
}

# open the dashboard a few seconds after the server starts
Start-Process powershell -WindowStyle Hidden -ArgumentList "-NoProfile", "-Command", "Start-Sleep 5; Start-Process http://127.0.0.1:8000"

Write-Host "Agent Station on http://127.0.0.1:8000  (Ctrl+C to stop, log: data\server.log)"
try {
    & "$Root\.venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8000 2>&1 |
        ForEach-Object { "$_" } | Tee-Object -FilePath "$Root\data\server.log"
} finally {
    if ($comfy) { Stop-Process -Id $comfy.Id -Force -ErrorAction SilentlyContinue }
}
