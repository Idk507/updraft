# Status

## Current phase

- Working: typed commands end to end (guard, host, engine, command bar, review pill), Watch-only by default, Drive on
  allowlisted apps (ADR 0006). Start with `run.ps1`. Verified live on the fixture app on 2026-12-16.
- Also working (ADR 0008, verified live 2026-12-16): terminal commands with a Confirm card, creating files and folders
  in `~/UpdraftWorkspace`, opening VS Code, searching the web in Chrome and answering from the results.
- Waiting on: the owner's evaluation of that build. Next in that list: read-only email.
- Also working (ADR 0007, verified live 2026-12-16): push-to-talk voice on NVIDIA-hosted Whisper (hold `Ctrl+Alt+U`
  or use the Mic button) and a tray icon. Tested with synthetic speech fed in place of the microphone; the owner's
  own voice on the real microphone is still to be tried.
- Next: settings screen for the API key, then the `.exe` and installer. Read-only email is still open.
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
