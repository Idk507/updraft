# Updraft: Windows-native real-time computer-use agent

Updraft lets a Windows 10/11 user talk or type, and an agent watches the screen and operates apps in
near real time, Skydive-style, with any model (NVIDIA NIM by default, cloud or local), user-first control
and a safety gate on every action. **Everything is Python 3.12** in one uv workspace, split into three
processes: **guard** (input hooks and pause), **host** (all Windows work and UI) and **engine** (all model
work). Host and engine talk over **protocol v1** on a local WebSocket; the message models live once in
the shared `updraft_protocol` package.

## Always-on rules

@docs/safety-invariants.md

## Read on demand (do not load unless the task needs it)

- `docs/PRD.md`: scope, users, non-goals, success metrics
- `docs/ARCHITECTURE.md`: processes, components, data flow
- `docs/protocol/protocol-v1.md`: every message between host and engine
- `docs/models/nvidia-nim.md`: NIM endpoints, model roles, speech, limits
- `docs/ROADMAP.md`: phases and gates; `docs/STATUS.md`: current phase (injected at session start)
- `docs/security/threat-model.md`; `docs/research/gap-analysis.md`; `docs/adr/` (read the relevant ADR before changing a decision)

## Repository map

```text
pyproject.toml          uv workspace root (dev tools, ruff, mypy, pytest config)
shared/updraft_protocol/   Pydantic v2 message models, used by host and engine (single source of truth in code)
host/updraft_host/         Windows host process
  capture/   windows-capture (WGC) and DXGI dirty rects, frame gate, masking, redaction
  uia/       UI Automation snapshot, events, pattern actions (uiautomation / comtypes)
  input/     SendInput executor via ctypes, motion curves, key map          <- safety-critical
  guard/     separate process: low-level hooks, hotkeys, pause event        <- safety-critical
  overlay/   PySide6 click-through overlay, companion, review pill          <- safety-critical
  audio/     sounddevice (WASAPI), VAD
  ui/        PySide6 tray, command bar, settings, onboarding
  link/      WebSocket client to the engine
host/fixture/              PySide6 test app with known controls
engine/updraft/            agent engine: session, planner, speculator, decide, router, grounding,
                           skills, speech, providers (nim first), safety (safety-critical), mcp, server.py
*/tests/                   pytest; host/tests/safety and engine/tests/safety must always pass
bench/                     Updraft-30, Updraft-Live, WAA-V2 runner, latency tools
docs/                      PRD, architecture, protocol, NIM notes, threat model, ADRs, status
```

## Commands (PowerShell, from repo root)

```powershell
./scripts/bootstrap.ps1                      # one-time setup
uv sync --all-packages                        # install / update everything
uv run pytest -q                              # all tests
uv run pytest host/tests/safety engine/tests/safety -q   # safety suites
uv run ruff check . ; uv run ruff format .
uv run mypy shared host engine
uv run python -m updraft.server               # engine
uv run python -m updraft_host --mode watch    # host (starts the guard process itself)
uv run python -m updraft.tools.nim_check      # list NIM models and measure latency
```

## Architecture rules

1. Only `host` calls Windows APIs (ctypes, pywin32, comtypes, WinRT); `engine` never touches Win32, UIA or input.
2. Only `engine` calls models; `host` never calls a provider.
3. Protocol v1 is the only host-engine seam. Message changes go through `/new-protocol-message`
   (spec in `docs/protocol/protocol-v1.md` + model in `shared/updraft_protocol` + fixture + test).
4. Pause and stop are decided in the **guard process** (its own GIL, no heavy work) and published through
   the Windows named event `Local\UpdraftPause`. The executor checks it before every input event and never
   waits on the engine, a model or the network.
5. Grounding order: MCP/API -> UIA -> OCR -> zoom search -> vision model; raw coordinates only near a
   target an earlier stage found.
6. Every mutating command passes `engine/updraft/safety/` before it is sent; the host re-checks the pause
   event and the confirm flag right before executing.
7. Models are reached through `engine/updraft/providers/`. NVIDIA NIM (OpenAI-compatible) is the default
   for every lane; model IDs live in `engine/config.toml`, never hard-coded.

## Conventions (details load from `.claude/rules/` for matching files)

- Python 3.12, full type hints, `ruff` + `mypy --strict` clean, Pydantic v2 models.
- `asyncio` in the engine; in the host, Qt event loop for UI, dedicated threads for capture and UIA (UIA on
  an STA thread), never blocking the Qt thread.
- Windows APIs through small typed wrappers in `host/updraft_host/win32/` (ctypes signatures declared once,
  `use_last_error=True`, errors raised as `OSError` with `ctypes.get_last_error()`).
- Logs: JSONL, never containing keys, frames or password text.
- Commits: Conventional Commits; one logical change per commit.

## Dev-machine safety (Claude Code must follow these)

- Updraft **acts by default** (owner's decision 2026-12-19, ADR 0012, which replaces the Watch-only default of ADR 0003
  and the allowlist of ADR 0006). Watch-only is one setting away. It may click and type in any app except a short
  denylist (Updraft itself, password managers, Windows Settings and admin tools, terminals). The guard process must be
  running and the audit log on. Terminal commands, files, opening apps and web search go through the tools of ADR 0008:
  everyday commands and files in the user's own folders run without a card, deleting, overwriting something that is not
  copied first, sending, paying and anything after reading untrusted text ask first. Live benchmark suites still run
  only inside a test VM.
- When Claude Code tests Updraft live on this PC, aim it only at the fixture app, Notepad, Calculator, a scratch
  folder and the test VM. Never at the owner's own browser profile, mail, chat, banking or password manager.
- Never read or print `.env`, `secrets/`, certificates or keys. Use placeholder keys in tests.
- Do not weaken hooks, permissions or safety invariants to make a test pass; ask the user.
- Prefer reversible edits; never force-push, `git reset --hard`, or delete outside build folders.

## How to work with the user

- The user is strong in Python and new to Windows internals: explain Windows-specific code (ctypes
  structs, message loops, COM apartments) briefly when you introduce it.

## Which helper to use

| Task | Use |
| --- | --- |
| Start a phase / check a gate | `/phase-kickoff <n>` / `/gate-check <phase>` |
| New Windows API wrapper (ctypes, pywin32, WinRT) | `/add-win32-interop`, subagent `win32-interop-expert` |
| New UIA-based action | `/add-uia-action` |
| New protocol message | `/new-protocol-message` |
| New model or NIM model role | `/add-model-provider`, `/nim-check` |
| New safety rule | `/add-safety-rule`, then subagent `safety-reviewer` |
| Prompt-injection tests | `/red-team-injection` |
| Benchmark task / latency numbers | `/add-benchmark-task` / `/latency-report` |
| Record a decision | `/write-adr` |
| Any change to guard, input, overlay, capture, safety/ | subagent `safety-reviewer` before you finish |
| Docs: Windows APIs | MCP `microsoft-learn`; libraries: MCP `context7` |

## Definition of done

- `uv run pytest -q` passes, safety suites included; `ruff` and `mypy` clean.
- New behaviour has tests; safety-critical behaviour has a test named after the invariant it protects.
- Protocol, docs and STATUS updated when behaviour or gates change.
- `safety-reviewer` has reviewed any diff touching guard, input, overlay, capture or `engine/updraft/safety`.
