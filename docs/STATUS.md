# Status


## 2026-12-16 night: ask my laptop, evals, new look

- Answers "why is my laptop lagging" and "what is using my storage" from a read-only `system_info` tool, no Confirm card.
- Confirmed terminal commands may run for 15 minutes, with progress in the bar.
- A command is stopped once it has written 5 GB (10 GB if confirmed), or 100 MB with under 2 GB of disk free.
- New Confirm card and Markdown answers (screenshots in `docs/design/screenshots/`).
- 30 task evals in `bench/evals/`: 29/30 (baseline 27/30 and 26/30).
- Checked on the installed build: laptop questions 9/9 checks, voice + Confirm + Stop 12/12 checks. 721 tests pass.
- Open: owner to judge the look on a real screen; a real large `docker pull`; touching the mouse or keyboard still
  stops a long command (INV-1), which is a product decision for the owner.

## Current phase

- Working: typed commands end to end (guard, host, engine, command bar, review pill), Watch-only by default, Drive on
  allowlisted apps (ADR 0006). Start with `run.ps1`. Verified live on the fixture app on 2026-12-16.
- Also working (ADR 0008, verified live 2026-12-16): terminal commands with a Confirm card, creating files and folders
  in `~/UpdraftWorkspace`, opening VS Code, searching the web in Chrome and answering from the results.
- Waiting on: the owner's evaluation of that build. Next in that list: read-only email.
- Also working (ADR 0007, verified live 2026-12-16): push-to-talk voice on NVIDIA-hosted Whisper (hold `Ctrl+Alt+U`
  or use the Mic button) and a tray icon. Tested with synthetic speech fed in place of the microphone; the owner's
  own voice on the real microphone is still to be tried.
- Also working (ADR 0009, verified 2026-12-16): Settings window (API key in Credential Manager, suggest / do mode) and
  a Windows installer built by `packaging/build.ps1`. Installed, tested end to end including voice, and uninstalled.
- Next: see `docs/proposals/next-phase.md`.
- Phase gates below have not been formally measured (`/gate-check`); Updraft-30 and live suites still need a VM.

## Gates

| Phase | Verdict | Date | Git SHA | Notes |
| --- | --- | --- | --- | --- |
| 1 | - | - | - | - |
| 2 | - | - | - | - |
| 3 | - | - | - | - |
| 4 | - | - | - | - |
| 5 | - | - | - | - |

## Open decisions

- Product name (placeholder "Updraft")
- Default NIM models per lane (planner, decide, ground, speech): pick after `/nim-check`
- Hosted NIM vs self-hosted NIM (WSL2 + GPU) for daily development, measured from India
- Licence and when to open the repository
