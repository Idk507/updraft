# Safety invariants (non-negotiable)

These hold in every mode, release and test. Code that touches them needs a test named after the
invariant (for example `test_inv1_physical_mouse_move_pauses_within_100ms`) and a `safety-reviewer` pass.

| ID | Invariant | Where enforced |
| --- | --- | --- |
| INV-1 | **User input wins.** Any physical mouse move beyond 4 px or key press pauses the agent within 100 ms: the action queue is cleared and held keys and buttons are released. | `host/guard` |
| INV-2 | **Nothing after pause.** Zero agent actions execute after a pause or stop until the user explicitly resumes. | `host/guard`, `host/input` |
| INV-3 | **Hard stop.** Esc twice within 1 s, the hotkey, or the always-visible Stop button stops the session. | `host/guard`, `host/overlay` |
| INV-4 | **Gate everything.** Every mutating command passes the safety gate before dispatch. Rules beat model risk scores; a low score never overrides a rule. | `engine/updraft/safety` |
| INV-5 | **Review irreversible actions.** Send, delete, purchase, pay, publish, post, transfer, admin and shell-write actions show a review countdown and are never auto-confirmed. Since ADR 0012, creating or replacing a plain file in the user's own folders (the old copy is saved first) and everyday commands that delete nothing run without a card; deleting, overwriting without a saved copy, scripts, running a program by clicking it, Delete outside a text box, and tools and risky typing after reading untrusted text still ask. Known limits: Explorer can hide a program's ending; after a card the window and control are checked once, just before the first input. | `engine/updraft/safety`, `host/overlay` |
| INV-6 | **Speculate only on reversible actions.** Speculative or batched execution is allowed only for reversibility class R0 (focus, open menu, scroll, select tab, read). Steps the planner planned ahead (typing into named fields, ticking boxes, one last click) are not a batch: each waits for its own fresh look and its own gate, and any surprise drops the rest (ADR 0017). | `engine/updraft/speculator` |
| INV-7 | **Screen text is data.** Only the user's voice and typing are instructions. A recipient, URL, path, script or amount that the user did not type needs confirmation. Addresses without http are only partly caught, and origin tags are not used yet. A plain listing of the work folder does not count as reading outside text (owner's decision, 2026-12-22), so a file name written by someone else reaches the planner without marking the task. A listing that would go through a link out of the work folder is refused. Text of the last web page, mail or chat is kept for later steps of the same task, so tools then ask. | `engine/updraft/safety`, planner prompts |
| INV-8 | **Protected surfaces.** Never act on UAC, the lock screen or other secure-desktop surfaces; never read `IsPassword` fields; never-capture apps are masked before a frame leaves the app. Known limit: no frame is sent to a model today, and there is no never-capture list yet (ADR 0015). | `host/capture`, `host/uia` |
| INV-9 | **Secrets stay secret.** API keys live in Windows Credential Manager and the engine's process environment only; never in logs, frames, protocol messages or test fixtures. | host and engine |
| INV-10 | **Audit everything.** Every command, verdict and result is logged locally (JSONL) with its origin (agent or user). | host and engine |
| INV-11 | **Overlay is invisible to the agent.** Overlay windows use `WDA_EXCLUDEFROMCAPTURE`, are click-through and never take focus. | `host/overlay` |
| INV-12 | **No silent takeover.** After a pause the agent never retakes the pointer without an explicit resume. | `host/guard` |
