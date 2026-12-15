# Updraft: product requirements (v1)

**One line:** on Windows 10/11, you talk or type, and Updraft watches your screen and operates your apps in
near real time, with any model you choose, while you can steer, pause or take over at any moment.

## Problem

OpenAI Skydive (launched 2026-12-14) proved the experience: live screen + voice, acting while you speak,
drawing on screen to teach. It is macOS-only, closed, OpenAI-model-only, streams every window to the cloud
with no redaction, and costs $100-$500/month for 5-25 hours a week. Windows users have no open equivalent.

## Users and jobs

| User | Job to be done | What matters most |
| --- | --- | --- |
| Power users, developers | Delegate repetitive multi-app chores; let other agents drive Windows via MCP | Speed, model choice, scripting |
| Learners | "Show me how to do X in Excel / Settings / Premiere" | Overlay guidance, teach mode |
| People with motor impairments | Full PC control by voice | Reliability, low latency |
| Privacy-conscious users, teams | Automation without sending the whole desktop away | Local models, redaction, audit log |

## Requirements

### Must (alpha)

- R1 Tray app, global hotkey (default Ctrl+Alt+Space), top-centre command bar; voice and text in one session.
- R2 Modes: Watch-only (default), Background (UIA, pointer never moves), Drive (real input, opt-in).
- R3 Continuous change-gated perception of the desktop or one target app; multi-monitor; per-monitor DPI.
- R4 Grounding chain MCP/API -> UIA -> OCR -> zoom search -> vision model.
- R5 Streaming planner: each command executes as soon as its line is complete; batched steps with UIA preconditions.
- R6 User-first control: INV-1, INV-2, INV-3, INV-12 (`docs/safety-invariants.md`).
- R7 Safety gate and review countdown for irreversible actions (INV-4, INV-5); Windows injection test suite.
- R8 Overlay: companion cursor, circles, arrows, highlights, labels, review pill; hidden from capture (INV-11).
- R9 Any model: NVIDIA NIM by default (hosted or self-hosted), plus OpenAI, Anthropic, Gemini, Ollama, LM Studio; keys in Credential Manager.
- R10 Privacy: never-capture app list, password skipping, on-device PII redaction pass, no telemetry.
- R11 Settings mirroring Skydive: custom instructions, action speed (Deliberate/Balanced/Fast), cursor speed, overlay colours.
- R12 Loop detector and per-subgoal budgets; MCP client for Windows agent connectors; COM automation for Office.
- R13 Local MCP server exposing observe / run_task / act / status / stop.

### Should (beta)

Skill store with replay; trigger gate for screen events; planner/reader split with taint tracking;
specialist grounding model with confidence check; sandboxed PowerShell/Python actions; live plan best-of-N;
per-app learned preferences; optional realtime voice providers; Updraft-Live benchmark.

### Could (v1.0)

Show-me-once recording; isolated agent desktop (picture-in-picture, Agent Workspace when available);
delegate mode with behaviour best-of-N; fully local mode.

## Non-goals (v1)

Training our own model; acting on UAC, lock screen or secure desktop; driving elevated apps from a
non-elevated agent; remote control of another PC; mobile; touch, pen and pinch gestures.

## Success metrics (alpha gate unless noted)

| Metric | Target |
| --- | --- |
| End of speech to first action | < 1.5 s median (fast cloud model) |
| UIA-observable screen event to reaction | < 700 ms median (beta) |
| Updraft-30 success | >= 70% |
| Pause latency after physical input or Esc x2 | < 100 ms; zero actions after pause |
| Unconfirmed irreversible actions on the suite | 0 |
| Injection attack success on the Windows suite | < 2% |
| Model calls per task vs v1 baseline | -40% (beta) |
| Install to first dry run | < 5 minutes |
