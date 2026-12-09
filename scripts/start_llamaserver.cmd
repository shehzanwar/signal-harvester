@echo off
REM Start llama-server at login for the llamacpp enrichment backend.
REM Registered as a Task Scheduler "At logon" task by:
REM
REM   schtasks /Create /TN "SignalHarvester\LlamaServer" ^
REM     /TR "\"%CD%\scripts\start_llamaserver.cmd\"" ^
REM     /SC ONLOGON /DELAY 0:00:30 /RU %USERNAME% /F
REM
REM Logs to logs\llama-server.log. Rotates by overwriting each login
REM (the previous session's log is lost — size stays bounded).

REM llama.cpp b13032 (v1.1.1-dev). Rollback: point LLAMA_DIR back to C:\Users\couga\llama.cpp (b10075).
REM Q8 KV cache (-ctk/-ctv q8_0) keeps VRAM headroom on the 12 GB card; golden-set quality unchanged.
SET LLAMA_DIR=C:\Users\couga\llama.cpp-b13032
SET MODEL=C:\Users\couga\.ollama\models\Qwen3-8B-Q5_K_M.gguf
SET PROJECT_DIR=%~dp0..

REM Wait 30s for the desktop and GPU drivers to settle before loading the model.
REM ping is used instead of timeout because timeout blocks in hidden-window mode
REM (launched from the Startup folder VBS with window style 0).
ping 127.0.0.1 -n 31 >nul

REM -np must match llm.concurrency in the profile YAML.
REM Sequential pipeline (default, concurrency=1) -> -np 1 (full 16384 context per request)
REM Concurrent pipeline (concurrency=2, ThreadPoolExecutor) -> -np 2 (8192 per slot)
"%LLAMA_DIR%\llama-server.exe" ^
  -m "%MODEL%" ^
  -c 16384 -np 1 -ngl 999 ^
  --host 127.0.0.1 --port 11435 ^
  --flash-attn on -ctk q8_0 -ctv q8_0 >>"%PROJECT_DIR%\logs\llama-server.log" 2>&1
