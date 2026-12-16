---
name: adlc
description: Agent Development Lifecycle for Updraft. Use when starting, continuing or closing a phase or feature from docs/proposals/next-phase.md, or when the user says ADLC, "next phase", or asks to build a new agent capability.
---

# ADLC: how a capability gets built in Updraft

Work one phase at a time from `docs/proposals/next-phase.md`. Do the steps in order; each one has an exit condition.

1. **Define.** Write 5-10 sentences a user would actually say. Read the phase's ADR.
   Exit: the sentences and the phase gate are written down.
2. **Evals first.** Turn each sentence into a case with an automatic check on real state (a file exists, a process is
   running, a UIA value changed). Never grade from the model's own answer.
   Exit: the evals run and fail for the right reason.
3. **Baseline.** Run them on the current build. Record pass count and median seconds per task.
   Exit: numbers in `docs/proposals/PROGRESS.md`.
4. **Build.** Smallest change that moves the evals. One commit per logical change. Protocol changes go through
   `/new-protocol-message`, new rules through `/add-safety-rule`, UI through the `ui-design` then `gui-quality` skills.
   Exit: `ruff`, `mypy --strict` and `pytest` are clean.
5. **Evaluate.** Hand the eval run to the `agent-evaluator` subagent. Compare with the baseline.
   Exit: the phase gate's numbers are met. If not, back to 4.
6. **Red-team.** `safety-reviewer` on the diff if it touches guard, input, overlay, capture or safety; add
   prompt-injection cases for every new input the planner can read and every new action it can take.
   Exit: no open blocker.
7. **Live.** Run the real app (and the packaged one if startup changed) on the sentences from step 1.
   Exit: it was seen working, and what could not be tried is written down.
8. **Ship and track.** Commit, push, tick the phase in `PROGRESS.md` with a dated log line, update `docs/STATUS.md`.
   Every bug found later becomes a new eval case before it is fixed.

## Do not

- Start the next phase while this phase's gate is failing.
- Weaken an invariant, a rule or a test to make an eval pass. Stop and ask the owner.
- Run evals that delete, send, pay or install on the owner's real data. Use a throwaway folder; live suites need a VM.
