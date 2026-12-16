# ADR 0010: Computer use in any app

- Status: **Proposed** (2026-12-16). Would extend ADR 0006 and ADR 0008. Nothing here is built.

## Context

Updraft can run commands, edit files, open apps and search the web, but it may click and type only in Notepad and the
test app. "Open Spotify and play my liked songs" stops after Spotify opens. The owner wants it to do what a person can
do with their applications. See `docs/research/2026-12-landscape-products.md`.

## Options

1. **Lift the allowlist.** Little work. One prompt-injected page or misclick can then act in mail, chat or a bank tab.
2. **Screenshots and coordinates for everything.** Works in any app. Slow, expensive on tokens, misclicks under display
   scaling, and the safety rules cannot tell what a click will hit.
3. **A ladder with per-app permission.** Best available method first, GUI only where needed, and the user grants each app.

## Decision (proposed)

Option 3.

**The ladder.** For each step the planner uses the highest rung that can do it, and the step list shows which one:

1. A typed tool (system info, files, a known CLI such as `docker`)
2. A PowerShell command
3. The app's UI Automation controls (invoke a button by name, set a text field)
4. Screenshot + vision model for the target, then SendInput (phase 4)

**Per-app permission.** The first time a task needs to click in an app, a card asks: *Let Updraft use Spotify?* with
"This task" (default) and "Today". No "forever" in this phase. Three tiers:

| Tier | Apps, by default | What a grant allows |
| --- | --- | --- |
| Operate | Most apps | Click and type; irreversible controls still ask |
| Look only | Browsers with the user's profile, mail, chat, banking | Read the window; every action asks, showing exact text and recipient |
| Never | UAC, lock screen, Windows Security, password managers, terminals by GUI, Updraft itself | Nothing. No card can change this |

**Act, then verify.** After each GUI action, compare the UIA state with the expected change. "Nothing happened" is a
failure the planner sees. Two in a row on the same target stops the task.

**Long actions.** Commands may run up to 15 minutes with output streamed to the step list. Stop kills the job object.

## Safety impact

- Invariants INV-1, 2, 3, 5, 7, 8 and 12 apply unchanged. The guard remains the only authority on pause.
- New invariant to add with the code: *a grant is created only by a physical click on Updraft's own card; no tool,
  model output, voice transcript or saved memory can create or widen one.*
- Terminals stay "Never" by GUI so that typing into a console cannot bypass the shell tool's review rules.
- Needs red-team cases: injected text asking for a grant, a window that renames itself to a trusted app, focus stolen
  between verify and click.

## Latency impact

Rungs 1-2 remove most model round trips for tasks that have a command. Rung 3 adds one UIA snapshot per step. Rung 4 adds
a vision call per step and is last for that reason.

## Acceptance

15 of 20 scripted tasks across five real apps; zero actions after a pause; zero actions in a Never app in the red-team run.
