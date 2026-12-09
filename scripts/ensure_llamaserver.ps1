# Watchdog for the llamacpp enrichment backend. Checks whether llama-server
# is actually responding on :11435; if not, kills any stuck process and
# restarts it. publish.cmd and run_harvester.cmd call it as their first step,
# so llama-server is started on demand, right before the run that needs it.
# There is no login autostart (the HKCU Run entry was removed 2026-12-06:
# Windows was never executing it).
#
# Root cause this exists for: if llama-server crashes, nothing else restarts
# it. That silently broke every enrichment for over a day (2026-07-24 23:38
# through 2026-07-25 16:15+) across two scheduled runs before anyone noticed.

# llama.cpp b13032 (v1.1.1-dev). Rollback: point $llamaDir back to C:\Users\couga\llama.cpp (b10075).
# Q8 KV cache (-ctk/-ctv q8_0) keeps VRAM headroom on the 12 GB card; golden-set quality unchanged.
$llamaDir = "C:\Users\couga\llama.cpp-b13032"
$model    = "C:\Users\couga\.ollama\models\Qwen3-8B-Q5_K_M.gguf"
$errLog   = "S:\Projects\Agentic Info Harvest\logs\llama-server.log"
$watchLog = "S:\Projects\Agentic Info Harvest\logs\llama-server-watchdog.log"
$envFile  = "S:\Projects\Agentic Info Harvest\.env"

function Write-WatchLog($msg) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg" | Out-File -FilePath $watchLog -Append -Encoding utf8
}

# Reads NTFY_TOPIC from .env directly (no python -m harvester's dotenv loader
# available here — this is a plain PS1, not a harvester subprocess) so a
# restart still gets reported even though it auto-fixed itself: repeated
# restarts are a sign of a deeper problem (thermal shutdown, driver issue,
# out of VRAM) worth knowing about even when each individual one self-heals.
function Send-Ntfy($title, $message) {
    if (-not (Test-Path $envFile)) { return }
    $topicLine = Get-Content $envFile | Where-Object { $_ -match '^NTFY_TOPIC=' } | Select-Object -First 1
    if (-not $topicLine) { return }
    $topic = ($topicLine -split '=', 2)[1].Trim()
    if (-not $topic) { return }
    try {
        Invoke-WebRequest -Uri "https://ntfy.sh/$topic" -Method Post -Body $message `
            -Headers @{ Title = $title; Priority = "high"; Tags = "warning,arrows_counterclockwise" } `
            -TimeoutSec 10 -UseBasicParsing -ErrorAction Stop | Out-Null
    } catch {
        Write-WatchLog "ntfy_send_failed: $_"
    }
}

$healthy = $false
try {
    $resp = Invoke-WebRequest -Uri "http://127.0.0.1:11435/v1/models" -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
    if ($resp.StatusCode -eq 200) { $healthy = $true }
} catch {
    # Any failure (connection refused, timeout, non-200) means unhealthy — fall through to restart.
}

if ($healthy) {
    exit 0
}

Write-WatchLog "llama-server not responding on :11435 -- starting"

# Clear out any hung/zombie process before relaunching, in case it's alive
# but wedged (not just absent). An absent server is the normal on-demand case;
# a wedged one is a fault worth an alert even after a successful restart.
$wasHung = [bool](Get-Process -Name "llama-server" -ErrorAction SilentlyContinue)
Get-Process -Name "llama-server" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Seconds 2

$server = Start-Process -FilePath "$llamaDir\llama-server.exe" `
    -ArgumentList "-m `"$model`" -c 16384 -np 1 -ngl 999 --host 127.0.0.1 --port 11435 --flash-attn on -ctk q8_0 -ctv q8_0" `
    -WorkingDirectory $llamaDir `
    -RedirectStandardError $errLog `
    -NoNewWindow -PassThru

# Record the pid so stop_llamaserver.ps1 can end exactly this server after the run.
$server.Id | Out-File -FilePath "S:\Projects\Agentic Info Harvest\logs\llama-server.pid" -Encoding ascii

# Poll until the model has loaded. The server answers 503 "Loading model" until
# then, and a fixed 10s wait reported a false failure (2026-12-03). Stop early if
# the process has exited, since it will never become ready.
$waitSeconds = 120
$timer = [System.Diagnostics.Stopwatch]::StartNew()
$ready = $false
$lastError = "no response"
while (-not $ready -and $timer.Elapsed.TotalSeconds -lt $waitSeconds) {
    Start-Sleep -Seconds 3
    try {
        $resp = Invoke-WebRequest -Uri "http://127.0.0.1:11435/v1/models" -TimeoutSec 5 -UseBasicParsing -ErrorAction Stop
        if ($resp.StatusCode -eq 200) { $ready = $true }
    } catch {
        $lastError = "$_"
        if ($server.HasExited) {
            $lastError = "llama-server exited during startup; see $errLog"
            break
        }
    }
}
$elapsed = [int]$timer.Elapsed.TotalSeconds

if ($ready) {
    Write-WatchLog "restart result: HTTP 200 after ${elapsed}s"
    if ($wasHung) {
        Send-Ntfy "llama-server restarted" "It was running but not responding, and has been restarted. Repeats may indicate a deeper issue (driver, VRAM, thermal)."
    }
} else {
    Write-WatchLog "restart result: still unreachable after ${elapsed}s -- $lastError"
    Send-Ntfy "llama-server restart FAILED" "Watchdog tried to restart llama-server but it's still unreachable. Needs manual attention."
}
