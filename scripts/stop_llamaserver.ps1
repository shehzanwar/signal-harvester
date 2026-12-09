# Stops the llama-server that ensure_llamaserver.ps1 started on demand, so the
# model leaves the GPU as soon as the run is done instead of staying resident
# all day. publish.cmd and run_harvester.cmd call it right after the pipeline
# step (the static build, export and git push need no GPU).
#
# Only stops a server this setup started: ensure_llamaserver.ps1 writes the
# process id to logs\llama-server.pid when it launches one. A server that was
# already running (a manual start, a benchmark) has no pid file and is left
# alone. Safe to run when nothing is running.

$watchLog = "S:\Projects\Agentic Info Harvest\logs\llama-server-watchdog.log"
$pidFile  = "S:\Projects\Agentic Info Harvest\logs\llama-server.pid"

function Write-WatchLog($msg) {
    "$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')  $msg" | Out-File -FilePath $watchLog -Append -Encoding utf8
}

if (-not (Test-Path $pidFile)) {
    Write-WatchLog "stop: no pid file -- server was not started by a run, leaving it"
    exit 0
}

$serverPid = [int]((Get-Content $pidFile -TotalCount 1).Trim())
# Check the name too, so a recycled pid never takes down an unrelated process.
$proc = Get-Process -Id $serverPid -ErrorAction SilentlyContinue
if ($proc -and $proc.ProcessName -eq "llama-server") {
    Stop-Process -Id $serverPid -Force -ErrorAction SilentlyContinue
    # Wait for exit so the VRAM is actually free when this returns.
    $exited = $proc.WaitForExit(15000)
    Write-WatchLog "stop: llama-server pid $serverPid stopped after run (exited=$exited)"
} else {
    Write-WatchLog "stop: pid $serverPid not running (already gone)"
}
Remove-Item $pidFile -Force -ErrorAction SilentlyContinue
exit 0
