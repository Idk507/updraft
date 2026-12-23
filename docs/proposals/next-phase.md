# Proposal: Updraft, next phase

Date: 2026-12-16. Status: **proposed, not started.** Progress is tracked in [PROGRESS.md](PROGRESS.md).

## The goal

You say what you want in plain words and Updraft does it, using whichever is best: a command, an app's own
controls, or the mouse and keyboard like a person. "Open Docker and download these images." "Why is my laptop
lagging?" "What is eating my storage?" It remembers what you told it. It looks good.

## How the others do it

Full notes with sources: [products](../research/2026-12-landscape-products.md),
[Hermes and OpenClaw](../research/2026-12-landscape-open-source-agents.md).

| | How it acts | Memory | What we take | What we avoid |
| --- | --- | --- | --- | --- |
| **Sky / Skydive** (OpenAI) | Watches the screen, clicks and types, gives way when you touch the mouse. Skydive is Mac only today | Product memory | Stop the moment the user touches anything (we have this); "look at this window" hotkey; visible progress | Streaming the whole desktop to a cloud model |
| **Claude Cowork / computer use** | A ladder: connector or command first, browser next, mouse and keyboard last | Editable memory files | The ladder; permission per app, with expiry | One broad grant that outlives the task |
| **Hermes Agent** (Nous) | Shell, files, browser, Windows UIA + SendInput | Tiny curated Markdown in the prompt + SQLite full-text search over history | The memory shape; closest to our stack | A model auto-approving risky commands |
| **OpenClaw** | Shell, files, browser, skills, scheduled runs | Markdown + hybrid search | Structured task checkpoints; searchable past tasks | Skill marketplace, open ports, shell without prompts (all have led to real incidents) |
| **UFO2** (Microsoft Research) | UIA + native APIs + vision | Past runs as examples | Prefer APIs over clicks: far fewer steps in their paper; check every click had an effect | - |

Three lessons:

1. **Clicking is the last resort.** `docker pull nginx` beats forty clicks in Docker Desktop. Use the mouse when there is
   no better way.
2. **Visible progress is most of "feels good".** Model calls take seconds; a step list makes that fine.
3. **Memory is the most attacked part.** Both open-source agents can be poisoned by text on a web page. Memory needs an
   approval step from its first day.

## Where Updraft is today (measured 2026-12-16)

Real planner and safety gate, on the owner's laptop. First step only for the requests; nothing risky was executed.

| You ask | What it does today | Gap |
| --- | --- | --- |
| Find every TODO in my files (grep) | Writes a `Select-String` command, asks you to confirm | Works |
| Show me notes.txt (cat) | `Get-Content`, runs without asking | Works |
| Replace draft with final (sed) | Reads the file, then proposes the edit. The edit itself works in the tool runner | Works |
| Move notes.txt to archive (mv) | `Move-Item`, asks you to confirm | Works |
| Why is my laptop lagging? | Proposes a RAM + top-processes script, asks to confirm | Asks permission just to *look*; answer is raw text |
| What is using my C: storage? | Proposes a recursive scan of `C:\` | Commands are killed after 90 s; a full scan takes longer |
| Open Docker and download nginx | Proposes opening Docker Desktop | A pull can outlast the 90 s limit; no progress shown |
| Open Spotify, play my liked songs | Proposes opening Spotify | **Stops there.** Clicking is allowed only in Notepad and our test app |

So the bash-style tools exist. What is missing is: long tasks, clicking in real apps, seeing apps that expose no
controls, memory, and a UI that shows what is going on.

## How we build it: ADLC

Every phase below goes through the same loop. The loop is written down as a skill: `.claude/skills/adlc/`.

1. **Define** the user sentences it must handle.
2. **Write the evals first**: those sentences, with an automatic pass/fail check.
3. **Measure the baseline.**
4. **Build** the smallest version that moves the evals.
5. **Evaluate**: evals, unit tests, latency.
6. **Red-team**: safety review and prompt-injection cases for whatever is new.
7. **Try it live**, supervised, on the real laptop.
8. **Ship and track**: commit, push, update `PROGRESS.md`. Every failure found later becomes a new eval.

A phase is done when its gate passes. We do not start the next one before that.

## The phases

| Phase | What you get | Main work | Done when | Size |
| --- | --- | --- | --- | --- |
| **0. Evals** | A score for Updraft, so "is it better?" has an answer | 30 everyday tasks with automatic checks; one command to run them in a sandbox folder | Baseline score is published in the repo | S |
| **1. Ask my laptop** | "Why am I lagging?", "What's eating storage?", "Pull these Docker images" | Typed read-only system tools that need no Confirm; long-running commands with progress and Stop; deny rule for reading stored credentials | 10/10 diagnostic evals; a 5-minute pull completes and Stop kills it in under 1 s | M |
| **2. New look** | An interface you like opening | [Redesign brief](../design/ui-redesign-brief.md) + `ui-design` skill: type, step timeline, readable Confirm card, Markdown answers | You approve screenshots; `gui-quality` checks pass | M |
| **3. Computer use in any app** | "Play my liked songs on Spotify" | [ADR 0010](../adr/0010-computer-use-in-any-app.md): per-app permission, UIA actions, check each action had an effect | 15/20 tasks across 5 real apps; zero actions after a pause | L |
| **4. Eyes** | It works in apps that expose no controls | Screenshot + NVIDIA vision model as the last rung, with masking before anything leaves the laptop | 10/15 tasks in apps where UIA finds nothing; password fields never captured | L |
| **5. Memory** | "Remember my projects are in D:\Work" and it does | [ADR 0011](../adr/0011-memory.md): local store, you approve every saved fact, searchable task history | Recall evals pass; **zero** memories written by injected web or file text | M |
| **6. Teach it once** | "Save that as my Monday routine" | Named recipes from a successful run; replay goes through the same safety gate | 5 routines replay correctly, at least 2x faster than the first run | L |
| **7. Give it to people** | A download link | Code signing, onboarding, update check, injection suite, benchmark in a VM | Clean install on a PC that has never seen the project | M |

Suggested order: 0, then 1 and 2 in parallel (they touch different code), then 3, 4, 5, 6, 7.

## Rules that do not change

- Touch the mouse or press Esc twice and it stops.
- Delete, send, pay, install and admin actions always show you the real action first.
- Text on a screen, web page or file is data. It never gives Updraft instructions and never writes memory by itself.
- Keys stay in Credential Manager.

"It can do anything a person can" is the target for *capability*. These four rules are what make it safe to leave that on.

## Risks, honestly

- **NVIDIA-hosted models may not be strong enough for long GUI tasks.** Phase 0 will show it early. The provider layer
  already allows another model for the planner if so.
- **Screen control on Windows misclicks**, especially with display scaling. That is why phase 3 checks every action and
  why clicking is the last resort.
- **Cost and rate limits**: vision steps use many more tokens. Phase 4 measures this before it becomes the default.

## Decisions that are yours (none block phase 0 or 1)

1. Bundle the **Inter** font for the new UI? Recommended: yes (free, OFL licence). The old design spec said no custom font.
2. May read-only system questions run **without a Confirm card**? Recommended: yes, for a fixed list of typed tools only.
3. For phase 3, which five apps first? Suggested: Spotify, File Explorer, Docker Desktop, VS Code, WhatsApp.
   WhatsApp, Explorer and VS Code are on today's never-click list, so this is a deliberate change to ADR 0006.
