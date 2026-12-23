# Roadmap and gates

Part-time estimate (10-12 h/week). A phase starts only when the previous gate passes. Measure gates
with `/gate-check`; record results in `docs/STATUS.md`.

## Next up: voice access

A working typed-command build exists (Drive mode on allowlisted apps, 2026-12-16). Once the owner has evaluated it,
the next development phase is **voice access**, pulled forward from phases 4 and 5 below. Spec and milestones:
`docs/specs/voice.md`; decision: ADR 0007; research: `docs/research/voice.md`.
**Gate:** a spoken command completes on the fixture app; video and background speech start nothing; spoken input
never resumes the agent or approves a review; median key-release-to-first-action measured and published.

## Alpha (weeks 1-14)

| Phase | Weeks | Scope | Gate |
| --- | --- | --- | --- |
| 1 Foundations and benchmark | 1-2 | Repo, protocol v1 spec, threat model, fixture app, Updraft-30 with success checks; spikes: WGC capture rate/CPU, UIA coverage, `/nim-check` latency from this PC, speech-to-click latency | 10 fps capture < 5% CPU; UIA resolves >= 60% of suite targets by name |
| 2 Perception and action core (host) | 3-6 | Capture + dirty-rect gate + masking + **redaction pass**; UIA snapshot/events; SendInput executor; key map; Control (hooks, pause, Esc x2, Stop); Watch-only/Background/Drive | Scripted actions pass on fixture app; pause < 100 ms; zero actions after pause |
| 3 Agent engine and safety (Python) | 7-9 | Streaming planner, **batched actions + R0 speculation**, decision lane, grounding chain with **zoom search**, verification, **loop detector**, **router with MCP connectors and COM**; safety rules, review pause, audit log, **Windows injection suite**; typed requests only | 50% of Updraft-30 from typed requests; 0 unconfirmed irreversible actions |
| 4 App, overlay and voice | 10-12 | Tray, command bar, onboarding, settings; Direct2D overlay, companion, teach mode; WASAPI, AEC, VAD, addressed detection, streaming STT; act while speaking | 70% of Updraft-30; first action < 1.5 s median; 1 week of dogfooding |
| 5 Voice lane and hardening | 13-14 | Streaming voice lane (Riva ASR, optional Magpie TTS), optional realtime providers, request budget and rate-limit handling, self-hosted NIM mode, MCP server, packaged installer (PyInstaller or Nuitka), WAA-V2 subset | Safety suite clean; injection attack success < 2%; numbers published |

## Beta (weeks 15-22)

Skill store and replay; trigger gate; planner/reader split with taint tracking (CaMeL-style); specialist
grounding model + confidence; sandboxed PowerShell/Python actions; live plan best-of-N; per-app
preferences; Updraft-Live benchmark.
**Gate:** repeat tasks 2x faster than first run; model calls per task -40% vs alpha; Updraft-Live published.

## v1.0 (weeks 23-30)

Show-me-once recording; isolated agent desktop (PiP / Agent Workspace); delegate mode with behaviour
best-of-N; fully local mode. Next: small Windows desktop model trained on opt-in trajectories.
**Gate:** unattended tasks pass review in the agent desktop; local mode completes the local subset.
