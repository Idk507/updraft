# Progress

One line per thing that changed state. Newest first. The plan itself is in [next-phase.md](next-phase.md).

## Phases

- [x] 0. Evals
- [x] 1. Ask my laptop
- [ ] 2. New look
- [ ] 3. Computer use in any app
- [ ] 4. Eyes
- [ ] 5. Memory
- [ ] 6. Teach it once
- [ ] 7. Give it to people

## Done before this plan

- [x] Guard, host, engine; command bar; Stop; Confirm card; audit log
- [x] Terminal, files, open apps, web search (ADR 0008)
- [x] Push-to-talk voice on NVIDIA speech, hotkey, tray (ADR 0007)
- [x] Settings window, key in Credential Manager, Windows installer (ADR 0009)

## Log

- 2026-12-19: demo feedback (watch-only, bar stuck, no way back, bad cursor). Read Freefall; verdict revamp, not rebuild.
  `docs/research/2026-12-freefall-deep-dive.md`, `docs/adr/0012-revamp-not-rebuild.md` (Proposed). Stages R1 act, R2 orb shell, R4 cursor, R3 sight, R5 speed. Waiting for the owner's four decisions.
- 2026-12-16: phase 0. 30 task evals in `bench/evals/`. Baseline on 03b94e1: 27/30 and 26/30. After phase 1: 29/30 (one 90 s timeout).
- 2026-12-16: phase 2 stage 1. New Confirm card, Markdown answers with Copy, restyled bar. Screenshots in `docs/design/screenshots/`.
  Waiting for the owner to look at it on a real screen. Not started: step history, shadow, bundled font.
- 2026-12-16: phase 1. `system_info` tool (performance, storage) without a Confirm card: 10/10 diagnostic questions answered
  on the owner's laptop. Confirmed commands may run 15 min with live progress; a 5-minute command completed. Stored-key deny rule.
  Not yet tried: a real large `docker pull`.
- 2026-12-16: researched Sky/Skydive, Cowork, Hermes, OpenClaw; wrote the next-phase proposal, ADR 0010 and 0011 (both
  proposed), the `ui-design` and `adlc` skills, the `ui-designer` and `agent-evaluator` agents. Pushed to GitHub.
