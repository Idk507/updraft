# NVIDIA NIM as the default model provider

Checked 2026-12-15. NIM catalogs change often: confirm model IDs with `/nim-check` before using them.

## Endpoints

- **Hosted (NVIDIA API catalog):** base URL `https://integrate.api.nvidia.com/v1`, header
  `Authorization: Bearer $NVIDIA_API_KEY` (key from https://build.nvidia.com/settings). OpenAI-compatible
  `/chat/completions` with streaming, image input (`image_url` data URLs) and tool calling on supported models.
- **Self-hosted NIM:** Docker containers from `nvcr.io` on an NVIDIA GPU (Linux or WSL2), same
  OpenAI-compatible API on `http://localhost:8000/v1`. Use for privacy mode and lower latency.
- **Speech (Riva):** hosted ASR and TTS over gRPC at `grpc.nvcf.nvidia.com:443` with a per-model
  `function-id` metadata header, via `nvidia-riva-client`. Self-hosted Speech NIM also offers HTTP and a
  realtime WebSocket API.

## Model roles (candidates; verify IDs and image support with /nim-check)

| Lane | Candidate NIM models | Why |
| --- | --- | --- |
| planner (vision) | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning`; Nemotron 3.5 Super VL (early access); Qwen3.5/3.6 VL; Kimi K3 | Nemotron 3 Nano Omni is positioned by NVIDIA for computer-use perception loops; Super VL for multistep agentic work |
| decide (fast text) | Nemotron 3.5 Bolt E4B or another small Nemotron | Low latency for yes/no judgments |
| ground | Same VLM as planner at first; later a specialist grounding model self-hosted | Accuracy on dense UIs |
| speech | `nemotron-asr-streaming`, `parakeet-*` ASR; `magpie-tts-multilingual` TTS | Streaming English ASR; multilingual TTS |

## Limits and cautions

- Free hosted endpoints are trial services under NVIDIA's API trial terms, with rate limits. Fine for
  development; plan self-hosted NIM or a paid deployment for heavy use.
- Hosted calls send screenshots to NVIDIA's cloud. Respect the privacy level setting and redaction (INV-8).
- No hosted duplex voice-to-voice API was found in the catalog; the voice lane is streaming ASR ->
  planner -> optional TTS. Revisit if NVIDIA adds one.
- Some catalog models are marked deprecated over time; keep model IDs in config, not code.

## Config example (`engine/config.toml`)

```toml
[providers.nim]
base_url = "https://integrate.api.nvidia.com/v1"
api_key_env = "NVIDIA_API_KEY"

[lanes.planner]
provider = "nim"
model = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"   # verify with /nim-check
max_tokens = 512
temperature = 0.2

[lanes.decide]
provider = "nim"
model = "<small Nemotron text model from /nim-check>"
timeout_ms = 400

[lanes.ground]
provider = "nim"
model = "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"

[speech]
provider = "riva"            # riva | faster_whisper
server = "grpc.nvcf.nvidia.com:443"
asr_function_id = "<from the model's API page on build.nvidia.com>"
```
