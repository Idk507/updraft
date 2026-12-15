---
name: add-uia-action
description: Add a Background-mode action that operates a control through UI Automation patterns (Invoke, Value, Toggle, Selection, ExpandCollapse, Scroll) without moving the pointer, with precondition checks and tests. Use when the agent needs a new way to operate controls without the mouse.
argument-hint: "[action name] [UIA pattern]"
allowed-tools: Read, Grep, Glob, Edit, Write, Bash
---

Add UIA action: $ARGUMENTS

1. Engine: add the typed command in `engine/updraft/planner/commands.py` (element id or selector, value,
   `precondition`), its parser rule, and its reversibility class (`R0` reversible, `R1` reversible with
   effort, `R2` irreversible) in `engine/updraft/safety/reversibility.py`.
2. Protocol: reuse `actions` / `action.result` if the command fits; otherwise run `/new-protocol-message`.
3. Host: implement in `host/updraft_host/uia/actions.py` with `uiautomation` on the UIA STA thread.
   Before acting: check the `Local\UpdraftPause` event (INV-2), and that the element is enabled, on screen
   and not `IsPassword` (INV-8). Return a structured result (`ok`, `changed`, `error`).
4. Precondition: evaluate the command's precondition against the cached snapshot right before acting;
   on mismatch return `precondition_failed` so the engine falls back (INV-6).
5. Tests: fixture-app test in `host/tests/uia/` against `host/fixture` (marked `desktop`), parser test in
   `engine/tests/planner/`, reversibility test in `engine/tests/safety/`.
6. If the class is R1 or R2, run `safety-reviewer`.
