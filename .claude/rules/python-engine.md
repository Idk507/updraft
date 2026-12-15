---
paths:
  - "engine/**/*.py"
  - "engine/pyproject.toml"
  - "engine/config*.toml"
---

# Python engine rules

- Python 3.12 in the uv workspace. Add dependencies with `uv add --package updraft <pkg>`, never pip.
- Full type hints; `mypy --strict` and `ruff` clean. Import protocol models from `updraft_protocol` only.
- Concurrency: `asyncio` only. Every model call, speculation and tool call accepts cancellation; on
  `user.interrupt` the session cancels in-flight tasks within one event-loop tick.
- Model access only through `updraft/providers/` adapters implementing `ModelProvider`
  (`stream_plan`, `decide`, `ground`). **NVIDIA NIM is the default** (`providers/nim.py`,
  OpenAI-compatible `https://integrate.api.nvidia.com/v1`, key from `NVIDIA_API_KEY`). Thin `httpx`
  clients; no vendor SDKs except `nvidia-riva-client` for Riva speech gRPC.
- Model IDs come from `engine/config.toml` lanes (`planner`, `decide`, `ground`, `speech`), never hard-coded.
  NIM models differ in image support and tool calling: check capability flags in config before sending images.
- The planner streams one command per line; `planner/parser.py` dispatches each complete line at once.
  Commands are typed and carry a UIA precondition when batched.
- Every command goes through `safety.gate.evaluate()` before it is sent; the verdict is logged (INV-4, INV-10).
- Values carry an `Origin` (`USER`, `TRUSTED_APP`, `WEB`, `EMAIL`, `FILE`, `MODEL`). Untrusted origins can
  never fill a recipient, URL, path, script or amount without a confirm (INV-7).
- Prompts live in `updraft/planner/prompts/*.md`, versioned; never inline long prompts.
- Handle NIM free-tier limits: retry 429 with jittered backoff, surface "rate limited" to the user, never spin.
- Tests: pytest + pytest-asyncio; fake providers in `tests/fakes/`; recorded HTTP with `respx`. No network in unit tests.
