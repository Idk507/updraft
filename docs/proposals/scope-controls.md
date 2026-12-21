# Proposal: keep Updraft within the user's scope

Stages S1 and S2 built, 2026-12-21 ([ADR 0013](../adr/0013-scope-controls.md)); S3 to S5 not built. Based on [the research note](../research/2026-12-noca-five-controls.md) and a code inventory.

## Problem

ADR 0012 made Updraft act by default. The inventory found places where it can now be led outside the task with no card:

- Text read from the screen never marks a task as tainted, so a web page can ask for a click and get it.
- `double_click` on a script in Explorer, and `press delete` on a selected file or email, run without a card.
- `git clone` and `docker pull` from any host run without a card, so a URL can carry data out.
- "Irreversible" is a list of English words that misses Approve, Accept, Merge, Subscribe, Withdraw.
- The model's "Done" is not checked. It once said it had typed into Notepad when it had written a file.
- Programs Updraft starts can see credentials in environment variables such as `GH_PAT` or `DATABASE_URL`.

## Where Updraft stands against the five controls

| Control | Today | Missing |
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
| **S3 Observation binding** (controls 2 and 4) | Each snapshot has an id; a command names it; the host re-checks window and control at dispatch and after a card, else refuses and looks again. An approval is single use. | Tests that swap the control or window between looking and acting |
| **S4 No replay** (control 3) | "Dispatched" is logged before "done". After an interruption the outcome is "unknown" and the planner must look first. Repeating a command that is not safe to repeat asks. | Interrupt tests show no duplicate effect |
| **S5 Separation** (control 1) | Options to study: restricted token, a second Windows account, Microsoft MXC. Own ADR. | A decision, not code |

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
