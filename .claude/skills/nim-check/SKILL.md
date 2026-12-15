---
name: nim-check
description: Check NVIDIA NIM access and pick models - list available models, test image input and streaming on the configured lanes, and measure time-to-first-token from this machine. Use before choosing or changing NIM models, or when NIM calls fail or feel slow.
argument-hint: "[optional: filter text such as 'vl' or 'nemotron']"
disable-model-invocation: true
allowed-tools: Read, Grep, Glob, Bash, Write, Edit
---

Check NVIDIA NIM (filter: $ARGUMENTS).

1. If `engine/updraft/tools/nim_check.py` does not exist, write it first (stdlib + httpx only):
   - read `engine/config.toml`; key from the env var named by `providers.nim.api_key_env` (never print it);
   - `GET {base_url}/models`, print model IDs matching the filter;
   - for each configured lane: send a tiny streaming chat request (with a small test PNG when
     `supports_images = true`), record HTTP status, time to first token, total time, and whether the
     image was accepted;
   - print a table and write `bench/runs/nim-check-<date>.json`.
2. Run `uv run python -m updraft.tools.nim_check $ARGUMENTS`. If `NVIDIA_API_KEY` is missing, tell the user:
   `setx NVIDIA_API_KEY "nvapi-..."` and open a new terminal.
3. Report: models available that fit each lane, which lanes passed, time to first token per lane
   (vs the 500-800 ms planner target), and any 401/404/429 errors with the fix.
4. If a configured model is missing or deprecated, propose a replacement and update
   `engine/config.toml` only after the user agrees.
