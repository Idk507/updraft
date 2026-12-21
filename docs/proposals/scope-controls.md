# Proposal: keep Updraft within the user's scope

Stages S1 to S4 built, 2026-12-21, with review fixes on 2026-12-22 ([ADR 0013](../adr/0013-scope-controls.md)); not yet tried live in the running app. S5 not built, only studied ([ADR 0014](../adr/0014-separation-of-authority.md), Proposed). Based on [the research note](../research/2026-12-noca-five-controls.md) and a code inventory.

## Problem

ADR 0012 made Updraft act by default. The inventory found places where it can now be led outside the task with no card:

- Text read from the screen never marks a task as tainted, so a web page can ask for a click and get it.
- `double_click` on a script in Explorer, and `press delete` on a selected file or email, run without a card.
- `git clone` and `docker pull` from any host run without a card, so a URL can carry data out.
- "Irreversible" is a list of English words that misses Approve, Accept, Merge, Subscribe, Withdraw.
- The model's "Done" is not checked. It once said it had typed into Notepad when it had written a file.
- Programs Updraft starts can see credentials in environment variables such as `GH_PAT` or `DATABASE_URL`.

## Where Updraft stood against the five controls before this work

| Control | Then | Missing then |
| --- | --- | --- |
| Separation of authority | NVIDIA key kept out of commands; guard is a separate process | Same user rights as the owner; no sandbox; partial env filtering |
| Observation-bound actions | Target process pinned; overlay and window-under-point checks | No observation id; a changed control or window is not refused |
| Reconciliation, not replay | One command per turn | No dispatch record; an interrupted step's outcome is not tracked |
| Exact-call approvals | The card shows the command that runs; voice cannot answer | Not bound to what was on screen when approved |
| Evidence-gated completion | None | The model's claim is shown as fact |

## Rule for this work

Ordinary tasks must not get a new card. A control that makes Updraft ask about everyday work has failed.

## Stages

| Stage | Contents | Done when |
| --- | --- | --- |
| **S1 Close silent holes** | Ask before: double-click on a program or script; `delete` outside a text box; more irreversible words; `git clone` or `docker pull` from an unfamiliar host; typing a schemeless address with a path or query that the user did not give. Strip more credential variables, also for Chrome and Start-menu apps. | A test per rule; the 35 evals do not get worse; no new card in the ordinary-task tests |
| **S2 Receipts** (control 5) | The host records each action and its outcome, and the final answer shows those facts. "Done" after a failed or absent action says so. No second model. | The Notepad case can no longer claim what did not happen |
| **S3 Observation binding** (controls 2 and 4) | Each snapshot has an id; a command names it; the host re-checks window and control at dispatch and after a card, else refuses and looks again. An approval is single use. | Built. Tests that swap the control or window between looking and acting (`host/tests/safety/test_observation.py`); not yet tried on live apps |
| **S4 No replay** (control 3) | "Dispatched" is logged before "done". After an interruption the outcome is "unknown" and the planner must look first. Repeating a command that is not safe to repeat asks. | Built. Interrupt, timeout and restart tests (`host/tests/safety/test_no_replay.py`); not yet tried on live apps |
| **S5 Separation** (control 1) | Options to study: restricted token, a second Windows account, Microsoft MXC. Own ADR. | A decision, not code. Studied in ADR 0014; not decided |

## Not doing

- Running NOCA or OpenShell (needs WSL2 or Linux and Docker; the native Windows path is not production-ready).
- Tainting every task from screen text: nearly all clicks would ask.
- A second "assessor" model: latency and cost.

## Open for the owner (not built without a yes)

- Reading your Desktop, Documents and Downloads only when the task names that folder, else ask. It limits what a
  hijacked task can send to NVIDIA, and adds cards.

## Limits

S1 is pattern matching and narrows the holes; it does not close prompt injection. The agent still has the user's
rights until S5, so an approved script can undo any of this.

Known holes after S1: a harmful button labelled "Continue" or "Next" is still clicked; data can ride in a
`github.com` or Docker Hub path; Explorer can hide `.exe`, so a program's name may look like a folder's; a
configured git remote or `.lfsconfig` can point anywhere; data in a subdomain typed without `http` is not
recognised.

Tightened 2026-12-22 after a review: typed command lines and "Go" in Explorer ask; so do clicks on controls that
run code, `Get-` commands aimed at another machine or login, and moving a whole user folder. More shells,
interpreters and password stores are never acted in, and denied apps are refused by Start-menu name and shortcut
target too.

Known holes after that:

- Control Panel is a window of `explorer.exe` and is not told apart from a folder without opening it.
- In Explorer a full path to a program without its ending, outside the Windows folder, looks like a folder. A box
  not named "Address" or "Search", and clicking an address suggestion, are not checked.
- Run controls are found by English names; a play icon labelled otherwise is clicked.
- Versioned names (`python3.13.exe`, `ubuntu2204.exe`) and other terminals are not on the never-act list, and any
  window titled "Updraft Fixture" from Python passes.
- A Start-menu entry that names no target (a Store app) or points at a script is opened after its card.
- `.py` files are still written without a card: ordinary coding tasks create them.

What S3 binds: a command on a control runs only from the latest snapshot, once, and only if the window (handle and
process, no other window of that app in front, not newly disabled by a dialog) and the control (type, name,
automation id, place inside the window within 8 px) are unchanged. A key press needs the same focused control.
Replacing text also needs the same text as before. An approval works once. For a Store app the process is the app
inside the frame, not the shared frame host; if that cannot be told, the step is refused.

Known holes after S3:

- The check is made once, just before the first input. A change while the pointer glides or text is being typed is
  not seen; each input is still held to the same process.
- Something drawn over the control without moving it (an overlay inside a web page, a popup of the same app that
  does not take focus) is not seen.
- A control that looks the same but now means something else passes, for example the same "OK" under a new message.
- A tick box or option that changed state is not noticed, so the click flips it back.
- Terminal, file and web commands act on no control, so their cards are single use but not tied to the screen.
- A target that keeps renaming or moving itself (a counter in the focused page's title) is refused every time;
  after three refusals in a row the task stops and names the check. A step that runs in between starts the count
  again. An app that does not give the focus back after the card gets the key press refused.
- A step refused when it was about to run shows as failed in the receipts; one refused on arrival is only
  in the audit log.

What S4 does: the host writes a `dispatch` record before a command runs. A command that was sent and then
stopped, blocked, errored, hit the time, output or disk limit, or has no result after a restart (last 48 hours)
is unknown, except one refused or stopped before any input was sent or any process started. A text that was
partly typed is unknown. Doing the same one again asks, on clicks and keys too. The planner is given the steps
that became unknown during the current task and told to look first. Approving the card settles it. Not asked
about: files and folders, opening apps, web reads, scrolling, navigation keys, and listing or reading commands. A plain non-zero exit is "failed", not unknown.

Known holes after S4:

- The match is exact: same kind of step, same app, same control type and name, or the same command line (for
  typing, the same length). The model can reach the same effect another way (Enter instead of a click, a
  double-click, a reworded command, another button) and is not asked.
- A control that renames itself after the step (Send becomes Sending...) is not recognised.
- A step that finished and was reported is never questioned, even if the app then lost it. Nothing checks the
  effect itself; "look first" is an instruction to the model, not enforced.
- Any input sent counts, also a pointer move or the click that focuses a box: a step refused after that (a
  password field has focus) is unknown although its main effect did not happen. A terminal command counts as
  started once the last pause check before it has passed.
- A stop that sent nothing can still show as "interrupted (unknown)" in the receipts, and after "continue" the
  journal is right but that line stays.
- An unknown step is remembered over a new task too, until it is approved or Updraft has restarted more than
  48 hours later. The same exact click in an unrelated task then asks once. The planner of that task is not
  told about it beforehand.
- An arrow key on a slider or spin box counts as navigation, so repeating it is not asked about.
- A stop in the instant between a command finishing and the host reading its result marks it unknown now, but
  the audit log says it finished, so a restart forgets it.
