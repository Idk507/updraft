# Freefall deep dive, and where Updraft falls short

Read on 2026-12-19: <https://github.com/walidboulanouar/freefall> at commit `67d3757` (MIT). I read the README,
BENCHMARKS, the Windows client README, the planner prompt, the instant-command grammar and the structure of the
safety gate. I did **not** run it. Nothing in the repo was executed; its "install with an AI agent" `curl | sh`
steps were not followed.

## 1. What Freefall is

An open-source clone of OpenAI Skydive: you talk or type, a companion cursor flies to the right spot, and it does it.

| Part | What it is | Size |
|---|---|---|
| Brain | Python 3.11 server (`src/freefall`): planner stream, fast "decision" model, safety gate, task list, STT | 30k lines |
| Mac app | Swift menu-bar app: popover, onboarding, companion cursor, overlay, confirm pill | 190 files |
| Windows and Linux clients | Rust, **headless command line** (`freefall-windows --text ...`) | 16k lines |
| Link | local WebSocket between client and brain | |

### How a request flows

1. The client **streams the screen** (only changed frames, downscaled) and the accessibility tree (`#N` elements).
2. The planner writes **one command per line** (`click X Y`, `type "..."`, `press ctrl+l`, `open "Docker"`,
   `say`, `done`). **Each line runs the moment it is finished**, while the model keeps writing. Up to 6 per turn,
   then a fresh screenshot.
3. A fast decision model answers small questions (is this for me, is it done, is this risky).
4. A rule-based safety gate (2.4k lines) checks every line. Then the executor acts.
5. "Instant commands" (`scroll down`, `next tab`, `open Safari`, `type hello`) skip the model completely: ~25 ms.

### What makes it feel good (the product, not the code)

| Idea | Detail |
|---|---|
| **It acts by default.** | The app's default mode is *Background*: it presses buttons and types through accessibility **inside the target app while your pointer stays still**. You keep working. |
| **It asks only for what cannot be undone.** | Sending, deleting, paying, entering credentials, quitting an app, closing a tab. Everything else just happens. |
| Four modes, one click | Dry-run, Background (default), Drive (real mouse, opt-in), Guide (explains and points, never acts). |
| **Esc twice stops everything.** | In every mode. Touching the mouse pauses it only in Drive and Dry-run. |
| Companion cursor | One small cursor with 7 states (idle, listening, thinking, working with a trail, paused, error, done). It flies to the target *before* acting, so you see what is about to happen. |
| Menu-bar popover | Ask field, mode switch, running task with steps, Stop. Out of the way, always one click away. |
| See it work first | Onboarding runs "scroll down" as a dry run with no key and no permission. A scripted **Demo** model needs no key. |
| Honest numbers | 87% success on 10 fixture tasks, 100% safety checks, 3.4 to 3.8 s median. Known failures are published. |
| Readiness file | `readiness.json` and `freefall doctor` say in plain words what is missing. |
| Per-app notes, MCP server, local Whisper | Extras. Not needed for us now. |

### What it does **not** have

- **No shell, file or system tools.** Freefall does everything through the GUI. Its prompt says "never use destructive
  cmd or PowerShell commands". Updraft is *ahead* here: `shell`, `write_file`, `make_folder`, `system_info`.
- **No good Windows UI.** The Windows client is a command-line preview. **Drive mode is refused** ("TODO"), nothing
  has been run on a real desktop, the MSI is unsigned, and there is no tray, popover or companion cursor on Windows.
  Those exist only in the Mac app. So we cannot "just use" its UI. We can copy its design.
- Windows Background mode needs `--private APP` (one named app) and shortcuts with modifiers need Drive.

## 2. Where Updraft is today (checked in the code, not remembered)

| # | What you see | Cause | Where |
|---|---|---|---|
| G1 | Everything says "Watch-only. Next I would...". It never does anything. | Default mode is Watch. Both the installed app and `run.ps1` start in it. In Watch mode the host only prints the next step. | `preferences.py:19`, `__main__.py:409` |
| G2 | Click and type work only in Notepad and a fixture app. | Allowlist, default `("fixture", "notepad.exe")`. Browsers, Explorer, terminals, VS Code and chat apps are on a never list. | `input/allowlist.py:13-25` |
| G3 | It cannot "see" Docker Desktop or any non-trivial app. | It observes UI Automation text only. **No screenshots go to a model.** (Freefall streams frames.) | `planner.py`, `server.py` |
| G4 | Minimise and then you cannot get back. | The tray icon is the only way back. Windows 11 puts new tray icons behind the "^" overflow. While the agent can act, minimise is ignored on purpose. | `shell.py:348`, `tray.py` |
| G5 | The bar sticks in one place and covers the screen. | `_place` centres it at the top every time. No dragging. | `shell.py:456-462` |
| G6 | The "moving icon" is bad. | There is **no companion cursor at all**. In Drive the real pointer jumps to each target in one step (absolute `SendInput`), with no warning first. | `input/sendinput.py:69-78` |
| G7 | Even simple writes ask. | Creating a file outside the work folder, any non-plain file type, every shell command except one read-only cmdlet: a card, scroll to the end, 30 s. | `rules.py` `_review_tool` |
| G8 | Slow on multi-step tasks. | One command per round trip, 15 steps maximum. Freefall streams up to 6 per turn. | `server.py:31` |
| G9 | Touching the mouse kills a long job. | INV-1 pauses the agent on any user input, in every mode. | `input/gate.py` |

G1 to G3 are **policy and missing features, not bugs**. We chose them in ADR 0003 and 0006 (watch-only default, an
allowlist, UI Automation first) to be safe on a machine with no VM. They made sense for a proof of concept. They are
the wrong defaults for a product you demo.

### What is good in Updraft and should stay

| Keep | Evidence |
|---|---|
| Planner, NVIDIA NIM provider, key storage, Settings, installer | Shipped, installer tested end to end |
| `system_info`, shell, file tools with a real safety gate | 10/10 laptop questions; 5-minute command ran; stored-key deny rule |
| 30 evals, 29/30; 721 tests | `bench/evals`, CI-style checks |
| Voice push-to-talk, 2.0 s release to text | Tested on the installed build |
| Audit log, Stop, Esc-style kill | Tested: Stop ends a command under 1 s |

## 3. Gap table: Freefall vs Updraft vs what you asked for

| You asked for | Freefall | Updraft today | Gap |
|---|---|---|---|
| Create, update, delete, write | Via GUI only | Tools exist, but Watch-only default blocks them | **Policy** |
| Works in any app (Docker, etc.) | Screen + accessibility, Mac | Notepad only; no sight | **Sight + policy** |
| Easy to find again after minimise | Menu-bar icon, always visible on Mac | Tray in overflow | **UI** |
| Movable, small, not hiding the screen | Popover; companion is small | Fixed, centred, large | **UI** |
| Nice cursor | Companion with 7 states, flies first | None; pointer teleports | **UI + input** |
| Fast | Streaming lines, instant commands | One step per call | **Engine** |
| Laptop questions | Not offered | Done | none |
| Asks only when risky | Yes | Asks a lot | **Policy** |

## 4. Verdict

**Revamp, do not rebuild, and do not adopt Freefall wholesale.** See ADR 0012. About 2,000 of our 12,200 non-test
lines (the shell, bar, card, tray and allowlist) get replaced. The engine, tools, gate, voice, settings, installer and
all tests stay. Freefall's Windows client cannot give us a working Windows product today, so adopting it would mean
doing Windows ourselves in Rust. We borrow its design and a few small pieces (MIT licence, keep the notice):
the mode model, the instant-command table, the prompt's Windows rules, the companion states.

## 5. Not verified

- I did not run Freefall (not on Mac; the Windows client is untested by its own authors).
- I did not measure its latency or success rate; all numbers above are its own published ones.
- I have not tried a Mochi-style floating orb in Updraft yet. It is the plan, not a result.
