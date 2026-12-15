# 0005. NVIDIA NIM is the default model provider

- Status: Accepted
- Date: 2026-12-15

## Context

The developer primarily uses NVIDIA NIM. NIM's hosted catalog (`https://integrate.api.nvidia.com/v1`) is
OpenAI-compatible, offers vision-language models (including Nemotron 3 Nano Omni, which NVIDIA positions
for computer-use perception), small fast text models, and Riva speech (ASR, TTS) over gRPC. The same
APIs can be self-hosted as NIM containers on an NVIDIA GPU.

## Options

1. **NIM default for all lanes, other providers optional** through the same `ModelProvider` interface.
2. A frontier cloud model as default, NIM optional.

## Decision

Option 1. One OpenAI-compatible adapter serves hosted NIM, self-hosted NIM, Ollama, LM Studio and vLLM.
Model IDs live in `engine/config.toml` lanes and are verified with `/nim-check`. Speech uses Riva through
`nvidia-riva-client`, with faster-whisper as an offline fallback.

## Consequences

Free hosted endpoints are trial services with rate limits, so the engine needs request budgeting and 429
handling. Open NIM models may trail frontier models on long, complex GUI tasks, which raises the value of
UIA-first grounding, skills and the router. Self-hosted NIM gives a private mode with the same code.

## Safety impact

Hosted calls send frames to NVIDIA's cloud: the redaction pass and never-capture list apply (INV-8).
Keys come from `NVIDIA_API_KEY` via Credential Manager (INV-9).

## Latency / cost impact

Unknown from India until measured: `/nim-check` records time to first token per lane in Phase 1.
