---
name: phase-kickoff
description: Start a roadmap phase - read its scope and gate, check the previous gate passed, and produce an ordered task plan with tests and owners. Use when the user says to start or plan a phase.
argument-hint: "[phase-number]"
disable-model-invocation: true
allowed-tools: Read, Grep, Glob, Write, Edit
---

Kick off phase **$ARGUMENTS** of Updraft.

1. Read `docs/ROADMAP.md` (the phase's scope, additions and gate) and `docs/STATUS.md`.
2. Confirm the previous phase's gate is marked PASS in `docs/STATUS.md`. If not, stop and list what
   is missing; offer `/gate-check <previous phase>`.
3. Break the phase into tasks of at most one day each, ordered so the riskiest OS work comes first and
   every safety-critical task is preceded by its failing test. For each task give:
   - outcome (one sentence), files or projects touched, tests that prove it,
   - which subagent helps (`win32-interop-expert`, `uia-grounding-engineer`, `agent-engine-architect`,
     `realtime-voice-engineer`), and whether `safety-reviewer` must review it.
4. Map each gate metric to the tasks that move it.
5. Write the plan to `docs/phases/phase-$ARGUMENTS.md` as a checklist and update the "Current phase"
   block in `docs/STATUS.md`.
6. Reply with the first three tasks and ask which to start. Explain any Windows-specific code as you
   write it.
