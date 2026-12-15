---
name: add-model-provider
description: Add a model provider adapter or a new NIM model role (planner, decide, ground, speech) behind Updraft's ModelProvider interface, with config entries and recorded-fixture tests. Use when integrating a new model, vendor or NIM endpoint.
argument-hint: "[provider or NIM model id] [lanes: plan|decide|ground|speech]"
allowed-tools: Read, Grep, Glob, Edit, Write, Bash, WebFetch
---

Add provider or model: $ARGUMENTS

1. Check the current docs. For NVIDIA NIM read `docs/models/nvidia-nim.md`, then confirm the model ID,
   image support, tool calling and context length with `/nim-check` or the model's page on build.nvidia.com.
   For other vendors use WebFetch on official docs or the `context7` MCP. Record URL and date in the
   module docstring.
2. If the provider is OpenAI-compatible (NIM hosted or self-hosted, Ollama, LM Studio, vLLM), reuse
   `engine/updraft/providers/openai_compat.py` with a new config entry instead of writing a new adapter.
3. Otherwise create `engine/updraft/providers/<name>.py` implementing only the requested lanes:
   - `stream_plan(ctx) -> AsyncIterator[str]` yields text so the parser can dispatch per line;
   - `decide(question, ctx) -> Decision` with a hard timeout (default 400 ms);
   - `ground(target, crop) -> GroundingResult` with a confidence.
4. Key from an env var named in config (`api_key_env`); never logged (INV-9).
5. Report token usage and latency per call to `updraft.metrics`; retry 429 with jittered backoff.
6. Add the lane to `engine/config.example.toml` with `supports_images` set correctly.
7. Tests with recorded fixtures (`respx`) in `engine/tests/providers/`: happy path, streaming split
   across chunks, image message format, timeout, 429 retry, cancellation mid-stream. Live calls only
   in tests marked `network`.
