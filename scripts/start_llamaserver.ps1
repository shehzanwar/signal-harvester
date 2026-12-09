# Manually start llama-server for the llamacpp enrichment backend (after a
# 30s settle delay). Not registered to run at login: the daily run starts the
# server on demand through ensure_llamaserver.ps1.

# llama.cpp b13032 (v1.1.1-dev). Rollback: point $llamaDir back to C:\Users\couga\llama.cpp (b10075).
# Q8 KV cache (-ctk/-ctv q8_0) keeps VRAM headroom on the 12 GB card; golden-set quality unchanged.
$llamaDir  = "C:\Users\couga\llama.cpp-b13032"
$model     = "C:\Users\couga\.ollama\models\Qwen3-8B-Q5_K_M.gguf"
$logFile   = "S:\Projects\Agentic Info Harvest\logs\llama-server.log"

# Wait for GPU drivers and desktop to settle before loading the model.
Start-Sleep -Seconds 30

# Start-Process detaches llama-server as its own independent process so this
# hidden PS window can exit immediately. Using & with *> in a hidden window
# causes the native exe to silently fail to start.
# -np must match llm.concurrency in the profile YAML.
# Sequential pipeline (default, concurrency=1) -> -np 1 (full 16384 context per request)
# Concurrent pipeline (concurrency=2, ThreadPoolExecutor) -> -np 2 (8192 per slot)
Start-Process -FilePath "$llamaDir\llama-server.exe" `
    -ArgumentList "-m `"$model`" -c 16384 -np 1 -ngl 999 --host 127.0.0.1 --port 11435 --flash-attn on -ctk q8_0 -ctv q8_0" `
    -WorkingDirectory $llamaDir `
    -RedirectStandardError $logFile `
    -NoNewWindow
