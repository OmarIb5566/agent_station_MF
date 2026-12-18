# Agent Station one-time setup. Everything lands inside this folder,
# except Ollama itself and its model store (%USERPROFILE%\.ollama), which Ollama's installer manages.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
$Root = $PSScriptRoot
Set-Location $Root
New-Item -ItemType Directory -Force -Path "$Root\data" | Out-Null
$Log = "$Root\data\setup.log"
$CmdLog = "$Root\data\setup-commands.log"   # command output, kept apart so two writers never share a file
"=== setup $(Get-Date -Format s) ===" | Set-Content $Log
$MinFreeGB = 40

function Log($m) { Write-Host $m; Add-Content -Path $Log -Value $m }
function Fail($m) { Log "STOPPED: $m"; Read-Host "Press Enter to close"; exit 1 }

function FreeGB($path) {
    $d = (Resolve-Path $path).Drive.Name
    [math]::Round((Get-PSDrive -Name $d).Free / 1GB, 1)
}
# Check before every download. Stops if free space would drop below 40 GB.
function Need($gb, $what, $path = $Root) {
    $f = FreeGB $path
    if (($f - $gb) -lt $MinFreeGB) { Fail "$what needs ~$gb GB but only $f GB free. That would drop below $MinFreeGB GB." }
    Log "Disk OK for $what : $f GB free, needs ~$gb GB"
}
function Run($exe, [string[]]$argv, $what) {
    Log "> $what"
    & $exe @argv 2>&1 | ForEach-Object { "$_" } | Tee-Object -FilePath $CmdLog -Append
    if ($LASTEXITCODE -ne 0) { Fail "$what failed (exit $LASTEXITCODE)" }
}

# ---------- 1. GPU ----------
$gpu = $null
try { $gpu = (& nvidia-smi --query-gpu=name,memory.total,driver_version --format=csv,noheader 2>$null) -join "; " } catch {}
if ($gpu) {
    Log "NVIDIA GPU: $gpu"
    $hasNvidia = $true
    $driverStr = ($gpu -split ",")[-1].Trim()
    $driver = [double]($driverStr.Split(".")[0])
} else {
    $hasNvidia = $false
    Log "No NVIDIA GPU found (nvidia-smi not available). Image generation will be skipped."
    Get-CimInstance Win32_VideoController | ForEach-Object { Log "  Video adapter: $($_.Name)" }
}
$gpu | Out-File "$Root\data\gpu.txt" -Encoding ascii

# ---------- 2. Ollama + qwen3:8b ----------
$ollama = Get-Command ollama -ErrorAction SilentlyContinue
if (-not $ollama -and (Test-Path "$env:LOCALAPPDATA\Programs\Ollama\ollama.exe")) {
    $env:Path += ";$env:LOCALAPPDATA\Programs\Ollama"; $ollama = $true
}
if (-not $ollama) {
    Need 2 "Ollama install" $env:USERPROFILE
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        Run "winget" @("install", "--id", "Ollama.Ollama", "-e", "--accept-source-agreements", "--accept-package-agreements") "install Ollama (winget)"
    } else {
        Log "> download OllamaSetup.exe"
        curl.exe -L -o "$Root\data\OllamaSetup.exe" "https://ollama.com/download/OllamaSetup.exe"
        Start-Process "$Root\data\OllamaSetup.exe" -ArgumentList "/SILENT" -Wait
        Remove-Item "$Root\data\OllamaSetup.exe" -ErrorAction SilentlyContinue
    }
    $env:Path += ";$env:LOCALAPPDATA\Programs\Ollama"
}
# Keep Ollama models on this drive (user-approved OLLAMA_MODELS user variable).
$ModelsDir = "$Root\ollama-models"
New-Item -ItemType Directory -Force -Path $ModelsDir | Out-Null
if ([Environment]::GetEnvironmentVariable("OLLAMA_MODELS", "User") -ne $ModelsDir) {
    [Environment]::SetEnvironmentVariable("OLLAMA_MODELS", $ModelsDir, "User")
    Log "Set user variable OLLAMA_MODELS=$ModelsDir, restarting Ollama"
    Get-Process "ollama app", "ollama" -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep 2
}
$env:OLLAMA_MODELS = $ModelsDir
try { Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 3 | Out-Null }
catch {
    Log "starting Ollama"
    $tray = "$env:LOCALAPPDATA\Programs\Ollama\ollama app.exe"
    if (Test-Path $tray) { Start-Process $tray } else { Start-Process ollama -ArgumentList "serve" -WindowStyle Hidden }
    for ($i = 0; $i -lt 15; $i++) {
        Start-Sleep 2
        try { Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 3 | Out-Null; break } catch {}
    }
}
if (-not ((& ollama list) -match "qwen3:8b")) {
    Need 6 "qwen3:8b model (5.2 GB)" $ModelsDir
    Log "> ollama pull qwen3:8b"
    & ollama pull qwen3:8b
    if ($LASTEXITCODE -ne 0) { Fail "ollama pull qwen3:8b failed" }
}
Log "Ollama models: $((& ollama list) -join ' | ')"

# ---------- 3. Python + venv ----------
$py = $null
if (Get-Command py -ErrorAction SilentlyContinue) {
    foreach ($v in @("3.13", "3.12", "3.11")) {
        & py "-$v" -c "import sys" 2>$null
        if ($LASTEXITCODE -eq 0) { $py = @("py", "-$v"); break }
    }
}
if (-not $py -and (Get-Command python -ErrorAction SilentlyContinue)) {
    $ok = & python -c "import sys; print(int((3,11) <= sys.version_info[:2] <= (3,13)))" 2>$null
    if ($ok -eq "1") { $py = @("python") }
}
if (-not $py) { Fail "Python 3.11-3.13 not found. Install it from python.org (tick 'Add to PATH'), then rerun setup.bat." }
Log "Python: $($py -join ' ')"
# full .exe names so PowerShell never resolves them to a function
function PyRun([string[]]$a, $what) { if ($py.Count -gt 1) { Run "$($py[0]).exe" (@($py[1]) + $a) $what } else { Run "$($py[0]).exe" $a $what } }

if (-not (Test-Path "$Root\.venv\Scripts\python.exe")) { PyRun @("-m", "venv", "$Root\.venv") "create .venv" }
Need 1 "app packages"
Run "$Root\.venv\Scripts\python.exe" @("-m", "pip", "install", "--no-cache-dir", "-q", "-r", "$Root\requirements.txt") "install app packages"

# ---------- 4. ComfyUI + SD 1.5 (NVIDIA only) ----------
if ($hasNvidia) {
    if (-not (Test-Path "$Root\ComfyUI\main.py")) {
        Need 1 "ComfyUI source"
        Log "> download ComfyUI"
        curl.exe -L -o "$Root\data\comfyui.zip" "https://github.com/Comfy-Org/ComfyUI/archive/refs/heads/master.zip"
        if ($LASTEXITCODE -ne 0) { Fail "ComfyUI download failed" }
        Expand-Archive "$Root\data\comfyui.zip" -DestinationPath "$Root\data\comfy_tmp" -Force
        Move-Item "$Root\data\comfy_tmp\ComfyUI-master" "$Root\ComfyUI"
        Remove-Item "$Root\data\comfyui.zip", "$Root\data\comfy_tmp" -Recurse -Force
    }
    $cpy = "$Root\ComfyUI\.venv\Scripts\python.exe"
    if (-not (Test-Path $cpy)) { PyRun @("-m", "venv", "$Root\ComfyUI\.venv") "create ComfyUI venv" }
    & $cpy -c "import torch, sys; sys.exit(0 if torch.cuda.is_available() else 1)" 2>$null
    if ($LASTEXITCODE -ne 0) {
        # --index-url (not --extra-index-url): PyPI only has the CPU build for Windows
        $cu = if ($driver -ge 580) { "cu130" } elseif ($driver -ge 570) { "cu128" } else { "cu126" }
        Need 6 "PyTorch CUDA ($cu, ~3.5 GB)"
        Run $cpy @("-m", "pip", "install", "--no-cache-dir", "--force-reinstall", "torch", "torchvision", "torchaudio",
                   "--index-url", "https://download.pytorch.org/whl/$cu") "install PyTorch $cu"
    }
    Need 1 "ComfyUI packages"
    Run $cpy @("-m", "pip", "install", "--no-cache-dir", "-r", "$Root\ComfyUI\requirements.txt") "install ComfyUI packages"
    $ckpt = "$Root\ComfyUI\models\checkpoints\v1-5-pruned-emaonly-fp16.safetensors"
    if (-not (Test-Path $ckpt)) {
        Need 3 "SD 1.5 fp16 model (2.1 GB)"
        Log "> download SD 1.5 fp16"
        curl.exe -L -o $ckpt "https://huggingface.co/Comfy-Org/stable-diffusion-v1-5-archive/resolve/main/v1-5-pruned-emaonly-fp16.safetensors"
        if ($LASTEXITCODE -ne 0 -or (Get-Item $ckpt).Length -lt 1GB) { Remove-Item $ckpt -ErrorAction SilentlyContinue; Fail "model download failed" }
    }
    $cuda = & $cpy -c "import torch; print(torch.cuda.is_available())"
    Log "ComfyUI torch CUDA available: $cuda"
}

# ---------- 5. video factory: voices + secrets template ----------
$voices = "$Root\data\voices"
New-Item -ItemType Directory -Force -Path $voices | Out-Null
foreach ($v in @(@("lessac", "en/en_US/lessac/medium/en_US-lessac-medium"), @("ryan", "en/en_US/ryan/medium/en_US-ryan-medium"))) {
    $name = Split-Path $v[1] -Leaf
    foreach ($ext in @(".onnx", ".onnx.json")) {
        if (-not (Test-Path "$voices\$name$ext")) {
            Need 1 "voice $($v[0])"
            Log "> download voice $name$ext"
            curl.exe -sL -o "$voices\$name$ext" "https://huggingface.co/rhasspy/piper-voices/resolve/main/$($v[1])$ext"
        }
    }
}
$sec = "$Root\data\secrets.json"
if (-not (Test-Path $sec)) {
@'
{
  "perplexity_api_key": "",
  "meta_app_id": "",
  "meta_app_secret": "",
  "facebook_page_id": "",
  "instagram_user_id": "",
  "tiktok_client_key": "",
  "tiktok_client_secret": ""
}
'@ | Set-Content $sec -Encoding ascii
    Log "Created data\secrets.json template. Fill it in, then run connect.bat."
}

# ---------- 6. settings ----------
$sf = "$Root\data\settings.json"
$s = @{}
if (Test-Path $sf) { (Get-Content $sf -Raw | ConvertFrom-Json).psobject.Properties | ForEach-Object { $s[$_.Name] = $_.Value } }
$s["comfy_enabled"] = [bool]$hasNvidia
$s | ConvertTo-Json | Set-Content $sf -Encoding ascii
Log "comfy_enabled = $hasNvidia"
Log "Free disk now: $(FreeGB $Root) GB"
Log "SETUP DONE. Run start.bat"
Read-Host "Press Enter to close"
