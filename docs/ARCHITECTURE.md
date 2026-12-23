# Architecture

All Python 3.12, one uv workspace, three processes on the user's PC (ADR 0004). Control and Safety can
veto everything else.

```text
                 Windows desktop and apps
                     ^ input        | capture, UIA, OCR
                     |              v
+----- guard (process) -----+   +---------------- host (process) ----------------+
| LL mouse/keyboard hooks   |-->| capture  uia  input*  overlay*  audio  ui  link |
| hotkeys, Esc x2           |   | checks Local\UpdraftPause before every input     |
| sets Local\UpdraftPause*  |   +--------------------------------------------------+
+---------------------------+          | frames, uia.snapshot, audio, action.result, user.interrupt
                                       v                       ^ actions, draw, say, confirm.request
                      +--------------- engine (process) ----------------+
                      | session planner speculator decide router         |
                      | grounding skills speech safety* providers mcp    |
                      +--------------------------------------------------+
                                       | HTTPS (OpenAI-compatible), gRPC (Riva speech)
                                       v
          NVIDIA NIM hosted (integrate.api.nvidia.com) | self-hosted NIM (WSL2 + GPU) | other providers

* = safety-critical (docs/safety-invariants.md)
```

## Why three processes

- **guard** owns the pause path. Python's GIL means a busy host (capture, Qt, UIA) could delay a hook
  callback; a tiny separate process with only a message loop keeps INV-1 under 100 ms. It sets a
  manual-reset named event `Local\UpdraftPause` and notifies the host over a local pipe.
- **host** owns all Windows work and the UI. Its executor checks the named event before every
  `SendInput` call and every UIA pattern action (INV-2).
- **engine** owns model calls and agent logic, so slow networks never touch the UI or the pause path.
  If the engine dies, the host pauses.

## Host components

| Component | Responsibility | Libraries / APIs |
| --- | --- | --- |
| capture | Per-monitor or per-window capture, frame gate (dirty rects + 256x160 luma diff), downscale 1280-1568 px, JPEG/WebP 0.7, crops, never-capture masking, PII redaction | `windows-capture` (WGC + DXGI duplication), numpy, OpenCV, `winrt` OCR |
| uia | Element list for target window, event-driven cache on an STA thread, pattern actions, `IsPassword` skip | `uiautomation`, `comtypes` |
| input | SendInput executor, motion curves per action speed, Unicode typing, clipboard paste for long text, focus | ctypes `user32` |
| guard | LL hooks, hotkeys, pause/stop/resume, agent-input tag filter (`dwExtraInfo`, `LLMHF_INJECTED`) | ctypes `user32`, `kernel32` (events) |
| overlay | Companion cursor, annotations, teach mode, review pill, Stop button; excluded from capture | PySide6 frameless translucent windows + `SetWindowDisplayAffinity` |
| audio | Mic capture 16 kHz mono, VAD, TTS playback | `sounddevice` (WASAPI), Silero VAD (ONNX) |
| ui | Tray, command bar, settings, onboarding; keys in Credential Manager | PySide6, `keyring` |
| link | WebSocket client, binary frames | `websockets`, `updraft_protocol` |

## Engine components

| Component | Responsibility |
| --- | --- |
| session | State machine Idle -> Listening -> Planning -> Acting -> Verifying -> Done, plus Paused, Confirming |
| planner | Streams one command per line; parser dispatches each complete line; batches carry UIA preconditions |
| speculator | Predicts the next R0 step with the decision lane; commits on match (INV-6) |
| decide | Fast bounded judgments (addressed speech, step done, risk, stale plan); heuristic fallback |
| router | MCP connector -> app API (COM via host) -> sandboxed script -> UIA -> pixels |
| grounding | UIA match, OCR match, coarse-to-fine zoom, vision model, confidence check |
| speech | Streaming ASR (NIM Riva Parakeet / Nemotron ASR, or local faster-whisper); optional TTS (NIM Magpie) |
| providers | `nim` (default, OpenAI-compatible), plus `openai`, `anthropic`, `gemini`, `ollama` adapters |
| safety | Rules, risk check, review requests, origin/taint tracking, audit log |
| mcp | Local MCP server and MCP client for Windows agent connectors |
| skills | Distil verified trajectories into reusable skills; retrieve and replay (beta) |

## Model lanes (defaults in `engine/config.toml`, see `docs/models/nvidia-nim.md`)

| Lane | Job | Default |
| --- | --- | --- |
| planner | Multi-step planning from frame + UIA list | NIM vision-language model |
| decide | Yes/no judgments in a few hundred ms | Small NIM text model |
| ground | Point at a target in a crop | NIM VLM, later a specialist grounding model |
| speech | Streaming speech to text | NIM Riva ASR (gRPC) or local faster-whisper |

## What runs today, and what is next

Working now (2026-12-16): `python -m updraft_host` starts the guard and the engine, shows the command bar, and runs
typed tasks end to end. Perception is UI Automation only (no frames sent yet), one planned action per model call, and
the executor is bound to one allowlisted app (ADR 0006). Not built yet: frames/vision grounding, speculator, router,
MCP, skills, tray and settings.

Next phase: **voice access** (ADR 0007, `docs/specs/voice.md`). It adds a second way to produce a task and leaves the
planner, safety gate, executor and guard where they are:

```text
typed text  ------------------------------------------+
                                                       +--> text.input --> planner --> safety gate --> executor
mic -> host audio + VAD -> audio.chunk -> engine ASR --+    (source: typed | voice)      |
                                                                                    guard can pause at any point
```

## Latency budget (target, "click the Send button")

VAD end + transcript 200-300 ms; decision lane 150-300 ms (parallel); first planner line 500-800 ms;
UIA grounding < 30 ms; safety < 150 ms (overlapped); dispatch + app 50-200 ms. Total about 1.0-1.5 s.
Hosted free NIM endpoints add network latency from India and are rate-limited; measure in Phase 1.
