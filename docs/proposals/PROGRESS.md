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

- 2026-12-28: built task history (`history`, `find in history X`), typed routines (`save that as routine monday`,
  `run monday`), a Memory tab in Settings, drag and drop (always a Confirm card) and optional spoken replies.
  Listing the work folder with `list_folder` no longer marks a task. Live test of the built app: history, routines,
  Memory tab, drag and typing worked; a routine could press Save three times and a drag could be reported failed
  (prompt adjusted, not re-tried live). Evals 34/35. After a pause in
  the middle of a drag no key is sent, so the item drops where the pointer is.

- 2026-12-25: a second cross-check of eight more requests: longer paragraphs are read, typing after a cancelled card
  adds to the task, volume keys, `list_folder` by size, "my calendar", "use Edge". Not tried live. Still open: page
  text is not kept once another app (Word) is in front.
- 2026-12-25: a cross-check of eight everyday requests found `~/Desktop` and `~/Documents` pointing at the old
  folders when OneDrive has moved them; fixed (`tools/folders.py`), with fewer needless cards. Evals 35/35.
  Not tried live: any of this in the running app.
- 2026-12-25: the owner delegated the open choices; a three-seat council settled them (ADR 0017). Built: up to 6
  steps per model call, Enter without a card for the user's own search words, Calculator reuse, changing a running
  task, `list_folder`, Start menu root and Store apps, 30 s cards. Screenshots: not built. Evals 34/35. Live: the
  form in one model call, and Enter in a search box. Not tried live: Store apps, changing a running task.
- 2026-12-25: the owner found Updraft too limited next to Skydive and Freefall, and set sandboxing aside: it has to
  work on the real laptop. ADR 0016 built: own Chrome with logins, switching between open windows, email drafts,
  right click, hover, wait, tab keys, a "what changed" report after each step, 40 steps, and a page reader that sees
  deep web pages (a mail form was invisible before). Screenshots and several actions per turn: see ADR 0017.
  Evals 35/35. Live, in a throwaway Chrome profile on a local test page: a three-field form filled and sent in one go,
  and a task over Chrome, Calculator and back to Chrome. Not tried: Gmail, or any page with the owner's logins.
- 2026-12-22: the owner decided a plain listing of the work folder no longer marks a task as read-outside-text.
- 2026-12-22: scope controls S3 and S4 built and review fixes made; Store apps judged by the app inside the frame
  (Settings was not blocked before); offline R3 parts, not wired in; ADR 0014 and 0015 proposed. None tried live.
- 2026-12-22: R5, first half: instant commands (`engine/updraft/instant.py`: "open/launch <known app>",
  "scroll up/down" on the largest Document) skip the model, not the gate. Not yet tried live. Left for the owner:
  up to 6 commands per turn (batching beyond R0 conflicts with INV-6) and "next tab" (ctrl+tab needs a gate
  change).
- 2026-12-21: S2 receipts, a write limit for commands and the Notepad fix built and reviewed; a model that times out
  is now tried last for 5 minutes. Evals 28/35 on the backup model (the main one took 40-80 s a call): three failures
  are cards after a plain `Get-ChildItem`, because any command output marks the task as read-outside-text. Open for
  the owner: should a names-only listing stop doing that? Not yet tried live: Notepad typing, receipts on screen.
- 2026-12-21: S2 receipts built (`host/updraft_host/receipts.py`): the answer ends with what the host saw happen, and
  a `dispatch` audit record is written before each command. Not yet seen in the running app.
- 2026-12-21: studied NVIDIA NOCA and its five scope controls; take the design, not the code (ADR 0013). Stage S1
  of [scope-controls.md](scope-controls.md) built. Next: S2 receipts. Open bugs: "type hello in Notepad" wrote a file; in an eval, the grep-todo command grew its output file until the
  checker ran out of memory (most likely a pipeline reading its own output). Nothing limits how big a command's file gets.
- 2026-12-19: demo feedback (watch-only, bar stuck, no way back, bad cursor). Read Freefall; verdict revamp, not rebuild.
  `docs/research/2026-12-freefall-deep-dive.md`, `docs/adr/0012-revamp-not-rebuild.md` (Accepted, all four decisions approved). Stages: R1 act, R2 orb shell and R4 gliding cursor are built and reviewed (safety-reviewer, three passes); R3 sight (screenshots) and R5 speed are next. Not yet seen on a real screen: the cursor gliding over a real app, DPI 125/150%. Known: `test_inv11_topmost_needs_setwindowpos` passes in its file but fails when run alone or after other files (desktop-dependent, unrelated to this work).
- 2026-12-16: phase 0. 30 task evals in `bench/evals/`. Baseline on 03b94e1: 27/30 and 26/30. After phase 1: 29/30 (one 90 s timeout).
- 2026-12-16: phase 2 stage 1. New Confirm card, Markdown answers with Copy, restyled bar. Screenshots in `docs/design/screenshots/`.
  Waiting for the owner to look at it on a real screen. Not started: step history, shadow, bundled font.
- 2026-12-16: phase 1. `system_info` tool (performance, storage) without a Confirm card: 10/10 diagnostic questions answered
  on the owner's laptop. Confirmed commands may run 15 min with live progress; a 5-minute command completed. Stored-key deny rule.
  Not yet tried: a real large `docker pull`.
- 2026-12-16: researched Sky/Skydive, Cowork, Hermes, OpenClaw; wrote the next-phase proposal, ADR 0010 and 0011 (both
  proposed), the `ui-design` and `adlc` skills, the `ui-designer` and `agent-evaluator` agents. Pushed to GitHub.
