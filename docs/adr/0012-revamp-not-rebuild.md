# 0012. Revamp Updraft into an agent that acts: keep the engine, replace the shell and the defaults

- Status: Accepted (2026-12-19). The owner approved D1 to D4 in chat. Supersedes the default in ADR 0003 and the
  allowlist and watch-only parts of ADR 0006.
- Built so far: R1 (act), R2 (orb), R4 (cursor), the instant commands of R5, and offline parts of R3 that are not
  wired in ([ADR 0015](0015-sight.md), Proposed); see the log in docs/proposals/PROGRESS.md. Terminals stay on the
  denylist, and so does claude.exe: typing into a terminal would bypass the review of terminal commands.
- Extended by [ADR 0016](0016-work-across-the-laptop.md) (own Chrome, other windows, email drafts).
- Evidence: [docs/research/2026-12-freefall-deep-dive.md](../research/2026-12-freefall-deep-dive.md)

## Context

The owner demoed Updraft and said it does nothing useful: every step shows "Watch-only. Next I would...", the bar
cannot be moved and hides the screen, after minimising there is no way back, and the pointer just jumps. They want it
to create, update, delete and write, to work in any app (open Docker, pull images), to feel like Skydive, and they
want the fix to be cheap.

Checked in the code: the causes are mostly **defaults we chose for safety on a PC with no VM** (watch-only default,
click and type only in Notepad and a fixture app, a bar that cannot be minimised or moved while the agent can act),
plus **three missing features**: no screenshots to a model, no companion cursor, no always-visible way back.
Freefall (the open-source Skydive clone) shows the product we want: it acts by default, asks only before things that
cannot be undone, and keeps a small always-there icon. Its Windows client, though, is a command-line preview with
Drive mode refused.

## Options

1. **Rebuild from scratch** (for example Electron like Mochi, or Rust like Freefall's clients). Cleanest UI, but it
   throws away 10,000 lines that work: planner, NIM provider, tools, gate, voice, settings, installer, 721 tests,
   30 evals. Weeks, not days. Rejected.
2. **Adopt Freefall wholesale.** Free brain and Mac UI. But Windows is a headless preview, untested on a real
   desktop, no tray or companion there, and it has no shell, file or system tools, which is the part you asked for.
   We would do the Windows client ourselves in Rust. Rejected.
3. **Revamp Updraft** (chosen). Replace about 2,000 of 12,200 non-test lines (the shell, command bar, review card,
   tray, allowlist). Keep the rest. Borrow Freefall's design and small pieces (MIT; keep its licence notice).

## Decision

Option 3, in five stages. Order matters: the first two are what a demo hits first, and they touch different files,
so they can run in parallel.

| Stage | What | Done when | Size |
|---|---|---|---|
| **R1 Act** | Default mode becomes **Do**. Ask only before what cannot be undone: delete, send, pay, credentials, overwrite without a copy, anything after reading untrusted web text. Create and update just happen, with an automatic undo copy in `~/.updraft/undo`. Shell: a short list of known verbs (`docker pull`, `git`, read-only cmdlets, copy, move) runs without a card, everything else still asks. Allowlist becomes a short denylist. | On this laptop, unattended: create a file on the Desktop, edit it, move it, `docker pull hello-world`; "delete it" shows one card. Evals 30/30 plus 6 new act cases. | 1 session |
| **R2 Shell** | A small draggable **orb** (about 64 px) that is always visible, remembers its place and snaps to an edge. Click opens a compact panel you can move and collapse. Minimise means "collapse to the orb", never "gone". Stop is on the orb while the agent acts. | Drag works and survives a restart; minimise leaves a visible orb; panel never covers more than it needs to; screenshots in `docs/design/screenshots`. | 1 session |
| **R4 Cursor** | A companion cursor on the passive overlay: glides (ease-out, about 250 ms) to the target before the click, with idle, working, paused and done looks. In Drive the real pointer follows the same path instead of jumping. | Video-free check: a test records the path points; the cursor is capture-excluded (INV-11). | 1 session |
| **R3 Sight** | Capture a screenshot, send it to the NIM vision lane (the `ground` lane already exists), act on pixel coordinates and on UI Automation `#N` elements. Prefer UIA Invoke and SetValue so the pointer does not move. | "Open Docker Desktop and open the Images tab" works; 5 new GUI evals pass in Notepad, Calculator and Docker. | 2 sessions, the biggest risk |
| **R5 Speed** | Up to 6 commands per turn, stopped if the screen changed. Add Freefall's instant commands (`scroll down`, `next tab`, `open X`) that skip the model. | Median GUI task under 15 s; instant commands under 100 ms. | 1 session |

Not doing now: memory (ADR 0011), teach-by-demo, Mac or Linux, MCP server.

## Consequences

- Updraft becomes useful on day one of R1, before any UI work.
- The safety model moves from "block by default" to "reversible by default, ask for the irreversible", which is how
  Freefall works. It depends more on the gate being right, so each stage gets a safety review and red-team cases.
- Plain-language CLAUDE.md rules about the dev machine become out of date after acceptance and need the owner to edit.

## Safety impact

These four are loosenings of rules the owner set earlier. **Owner decides each:**

| # | Change | Recommendation |
|---|---|---|
| D1 | Default mode Watch-only becomes Do (acts). Watch stays as a mode in the panel. | Yes. |
| D2 | Click and type allowed in any app except a short denylist: Updraft itself, password managers, Windows Settings, Registry Editor, MMC, Task Manager, Control Panel. Browsers, Explorer, VS Code, Docker, chat and mail become allowed, with a card before anything that sends. | Yes. WhatsApp, Explorer and VS Code were your open question. |
| D3 | User input pauses **clicks and typing** (INV-1) but no longer kills a running shell or file tool. Stop and a double Esc still stop everything. | Yes. Otherwise a 10-minute pull dies when you move the mouse. |
| D4 | Delete asks once (as Freefall does) instead of always asking for every write. | Yes. |

Kept: INV-2, INV-3 (Stop always reachable, now on the orb), INV-4 (host re-checks every command), INV-5 (the card shows
the whole command and Run waits until it was read), INV-7 (web text is untrusted; taint rule stays), INV-9 (the saved key
cannot be read), INV-11 (all new windows capture-excluded), INV-12 (audit log). New tests are named for the invariant.

## Latency / cost impact

R1 and R2: none. R3 adds one image per step (a vision call is about 1 to 3 s on NIM; unknown, measure with the new GUI
evals). R5 should cut round trips from one per command to one per six.
