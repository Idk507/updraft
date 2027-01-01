# Status

## Background mode

- A plain click, and filling an empty or replaced box in a native app, use the control's UIA pattern, so the
  pointer does not move. Everything else still uses SendInput. Tried live on the fixture app only.
- Safety review: pass with notes. A dialog opened by focusing that does not cover the button is not detected.

## 2026-12-22: scope controls, instant commands

Tested by unit tests and review only. **None of this has been tried live in the running app.**

- A command on a control runs only if the window and control are still the ones looked at; an approval works once.
- A step that may or may not have happened asks before it is repeated, also after a restart.
- "open/launch <known app>" and "scroll up/down" skip the model, not the gate.
- Store apps are identified by the app inside their frame, so Settings and Windows Security are blocked.
- Screenshot masking and point-to-control code exists but is not wired in: nothing new leaves the PC.
- Proposed, not decided: [ADR 0014](adr/0014-separation-of-authority.md) (separate the agent from the owner's
  rights) and [ADR 0015](adr/0015-sight.md) (send screenshots).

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

- Working: typed commands end to end (guard, host, engine, command bar, review pill). Since ADR 0012 it acts by
  default, in any app except a short never-act list; Watch-only is a setting. Start with `run.ps1`. Verified live on the
  fixture app on 2026-12-16.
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
- Licence (the repository is public on GitHub and has none)

## Fault fixes after pull request #2

- A question about history, routines, memory, the time or the date no longer changes the task, so a paused
  task survives it. Host and engine share one test for this (`updraft_protocol/questions.py`).
- "secretary" is no longer taken for a secret.
- Spoken replies hide short words as whole words only, and hide values uncovered by stripping markup.
- Background mode stops if focusing a control disables its window (a dialog opened).
- A drop is made only on the window that was at the destination before the pick-up; if not, the drag is
  cancelled and the pointer goes back first.
- Known limits, kept on purpose: an app that shows its own window or tooltip under the pointer during a drag
  has the drop refused; a window of the same app already covering the destination is not noticed; a pause
  during a drag drops the item where the pointer is (cancelling would need input after the pause, INV-2);
  running a saved routine can ask about an address that typing the same words would not (the host trusts
  only what was typed).

## 2026-12-30: overnight additions

Unit tests only. **None of this has been tried live in the running app.**

- "Undo" or "undo that" (exact) puts back the last file Updraft replaced, always after a Confirm card that names
  it. The host alone reads the undo index; the version there now is saved first, so undo again switches back.
- "Find my resume", "open the invoice from last week": a `find_files` tool over Desktop, Documents, Downloads and
  Pictures, names and dates only, 10 s limit, no card. Results count as outside text, so opening one asks.
- "Am I connected", "why is my internet slow": `system_info` topic `network`. The script was run once by hand on
  this PC; not tried through the app.
