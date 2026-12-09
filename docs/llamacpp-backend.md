# llama.cpp inference backend

Enrichment runs against a **standalone `llama-server`** (from llama.cpp) over its OpenAI-compatible
`/v1/chat/completions` endpoint. It is the only backend: one request per article, plus one
feedback-based retry if the JSON fails validation. The harvester only cares that the endpoint
answers, so any OpenAI-compatible server on `llm.base_url` works.

History: the pipeline originally used Ollama. On Ollama 0.32 / Windows its bundled llama-server crashed
mid-request (`wsarecv: connection forcibly closed`), which needed a pile of workarounds and turned a
~40-minute backfill into hours. Standalone llama-server removed the crashes and was about 50% faster
on the same GPU, so the Ollama backend was removed in v2.

## 1. Install (Windows, NVIDIA)

Download a recent Windows CUDA build from <https://github.com/ggml-org/llama.cpp/releases>. Pick the
`cuda` variant your driver supports; a Blackwell card (RTX 50-series, sm_120) needs a 2026 build.
There are **two zips to download from the same release**, and both go into the same folder
(for example `C:\Users\<you>\llama.cpp`):

1. `llama-bNNNNN-bin-win-cuda-<ver>-x64.zip`: binaries and ggml DLLs
2. `cudart-llama-bin-win-cuda-<ver>-x64.zip`: the CUDA runtime and cuBLAS DLLs (about 400 MB)

**Without the second zip the CUDA backend silently fails to load and everything runs on the CPU**
(about 5 t/s instead of about 90). If `llama-bench` reports `backend: CPU`, that is the cause.

Older builds (b10075) also needed two DLLs that were in neither zip: `nvcudart_hybrid64.dll` (copy it from
`C:\Windows\System32\DriverStore\FileRepository\nv_dispi.inf_amd64_*\`) and `libomp140.x86_64.dll` (the LLVM
OpenMP runtime). Builds from b13032 on ran without them. If a build fails to load with a missing-DLL error,
those are the first two things to check.

Keep each build in its own folder so a bad upgrade is a one-line rollback.

## 2. Run it

```
llama-server -m <path>\Qwen3-8B-Q5_K_M.gguf -c 16384 -np 1 -ngl 999 ^
  --host 127.0.0.1 --port 11435 --flash-attn on
```

- `-c 16384`: context window, matching the profile's `num_ctx`.
- `-np 1`: one decoding slot. Must match `llm.concurrency` in the profile; with `-np 2` the context is split per slot (8192 each).
- `-ngl 999`: offload all layers to the GPU.
- `--flash-attn on`: **required on Blackwell**; without it throughput collapses to well under 1 t/s.
- `--host 127.0.0.1`: keep it local. If you ever bind `0.0.0.0`, add `--api-key`.
- Optional `-ctk q8_0 -ctv q8_0`: quantizes the KV cache, which saves about 1 GB of VRAM for about a 6% speed cost. On the golden set it did not change tier accuracy.

`scripts/ensure_llamaserver.ps1` (health check and start, run first by `publish.cmd`, so the server is
started on demand) and `scripts/start_llamaserver.ps1` (manual start) hold the launch command; edit the
folder path there, and in `scripts/start_llamaserver.cmd`, when you change builds.
`scripts/stop_llamaserver.ps1` runs right after the pipeline step and stops the server that `ensure_llamaserver.ps1`
started (tracked by process id in `logs/llama-server.pid`), so the model is not resident all day. A server started by
hand has no pid file and is left running. Starting it again costs about 10 seconds.

### Alternative: llama-cpp-python's server

`pip install llama-cpp-python` ships an OpenAI-compatible server too, but its CUDA wheels do not bundle
the CUDA runtime, so `import llama_cpp` fails unless the CUDA Toolkit 13.x is installed. That is a
multi-GB detour, so the standalone binary above is the faster route.

## 3. Point the profile at it

```yaml
llm:
  backend: llamacpp
  base_url: http://localhost:11435/v1
  model: harvester-enrich   # any label; llama-server serves whatever GGUF it launched with
  num_ctx: 16384
  concurrency: 1
```

`LLM_BASE_URL` overrides `base_url` (the Docker container uses
`http://host.docker.internal:11435/v1`).

## 4. Performance (RTX 5070, 12 GB, Qwen3-8B Q5_K_M)

Measured on an otherwise idle GPU with full pipeline prompts: about 6,400 prompt tokens and about 250
generated. About 5,800 of the prompt tokens are the shared system prompt, which llama-server caches
between articles, so only a few hundred are processed fresh each time.

| Build | Prompt processing | Generation | Per article |
|---|---|---|---|
| b10075 | 4,589 t/s | 93 t/s raw, 83 t/s in the pipeline | 3.3 s |
| b13032 (v1.1.1-dev) | 4,797 t/s | 95 t/s raw, 83 t/s in the pipeline | 3.3 s |

A 357-article day is about 21 minutes of enrichment. Low throughput usually means something else is
using the GPU (check `nvidia-smi`) or the CUDA DLLs were not found (see section 1).

## 5. Validate before trusting a new build or model

Do not adopt on impression. Benchmark against the 50-article golden set and check **per-tier recall**,
not just overall accuracy: the set is about 72% T3, so a model that demotes T1/T2 stories can still
score higher overall.

```
python scripts/bench_model.py <label> <llama-server port> <golden runs> <real-batch size>
# example: a throwaway server on port 11436, golden x3 plus 60 real articles
python scripts/bench_model.py candidate 11436 3 60
```

The harness never posts to Discord or ntfy and opens the live database read-only. Results land in
`output/bench/bench_<label>.json` (tier accuracy, failures after retry, first-attempt invalid JSON,
tokens per second, peak VRAM). Accept a candidate only if accuracy, T1/T2 recall, failure rate and
speed all hold or improve.

For a new **llama.cpp build** also check raw throughput with `llama-bench -m <gguf> -ngl 999 -fa 1`
against the old folder, then run a few days in production before deleting the old build.

## 6. Rollback

Point the folder path in the launch scripts back at the previous llama.cpp folder and restart
llama-server. Model rollbacks are the same: point `-m` at the previous GGUF.
