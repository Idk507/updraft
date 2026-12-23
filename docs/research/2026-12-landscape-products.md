# How the leading computer-use products work (checked 2026-12-16)

Scope: OpenAI (Sky, ChatGPT/Codex computer use, Skydive), Anthropic (Claude Cowork, computer use), Microsoft (agent workspace, UFO2/UFO3), and what Updraft should borrow.

Source labels: **[P]** = vendor page, docs, paper or repo, opened. **[S]** = press or third-party write-up. **[I]** = my inference. Nothing here was tested hands-on.

## 0. What "Skydive" is

Skydive is real. OpenAI launched it on 2026-12-14 (two days before this note) as a real-time, voice-or-text computer-use mode inside the ChatGPT desktop app, **macOS only**. Windows is "being worked on", with no date. [P: [Meet Skydive](https://openai.com/index/meet-skydive/); [forum announcement, 2026-12-14](https://community.openai.com/t/meet-skydive-use-your-computer-at-the-speed-of-thought/1431315)]

It is a third thing, separate from both the 2025 Sky app and the existing Computer Use plugin:

| Date | Product | Status |
|---|---|---|
| May 2025 | Sky preview (Software Applications Inc.) | Closed alpha Mac assistant ([MacStories hands-on](https://www.macstories.net/stories/sky-for-mac-preview/)) |
| 2025-10-23 | OpenAI acquires the company | Said it would bring Sky into ChatGPT ([OpenAI](https://openai.com/index/openai-acquires-software-applications-incorporated/)) |
| 2026 | Codex / ChatGPT Computer Use (`@Computer`, `@AppName`) | Mac (background capable) and Windows (foreground only) ([docs](https://learn.chatgpt.com/docs/computer-use)) |
| 2026-12-14 | Skydive | Mac only; Pro outside EEA/UK/CH plus Business Premium ([OpenAI](https://openai.com/index/meet-skydive/)) |

## 1. OpenAI

### 1a. Sky (2025, historical)

- **Perceive:** both Command keys took a "Skyshot" of the frontmost window: a screenshot *plus* a text representation read through macOS APIs, not just OCR. [S, hands-on: [MacStories](https://www.macstories.net/stories/sky-for-mac-preview/)]
- **Act:** typed tools for Calendar, Messages, Notes, Mail, Finder, browser. User tools could be AppleScript, shell scripts, Shortcuts or saved prompts; it could write a new script when no tool fit. [same]
- **Approval:** in the alpha, every action on system apps needed manual authorization; multi-step actions showed as tabs confirmed step by step. [same]
- **UI:** hotkey opens a small floating field ready for typing; tinted from the wallpaper; an orb expands it into a full window with history. [same]
- **Failures:** alpha bugs and hallucinated results; no reasoning model at the time. [same]

### 1b. ChatGPT desktop / Codex Computer Use (ships on Windows today)

- **Perceive:** screenshots of app windows. OpenAI's docs do not describe the internals. A Windows bug report shows accessibility-only reads working while screenshots time out, so there is evidently a structured channel beside pixels. [P: [docs](https://learn.chatgpt.com/docs/computer-use); [issue 56614, 2026-10-24](https://github.com/openai/codex/issues/56614)]
- **Act:** pointer and keyboard. On Windows it owns the active desktop: the target must stay visible and you cannot use the session in parallel. On macOS it can work in the background, and opt-in "locked use" continues after the screen locks. [P: [docs](https://learn.chatgpt.com/docs/computer-use)]
- **Choosing a method:** prefer a plugin or MCP server when one exists, built-in browser for local web apps, Computer Use when the task needs visual operation. It will not automate terminal apps (those go through the sandboxed shell). [same]
- **Approval:** asks per app, with "Always allow" saved and revocable (Windows: `[computer_use.windows]` in `config.toml`). Cannot authenticate as admin or approve security prompts. File and shell actions keep their own sandbox/approval rules. [same]
- **Long tasks:** scheduled tasks with an inbox-style "Scheduled" view and unread markers. Local ones need the PC on and the app running; in read-only or workspace-write mode, calls that use desktop apps fail when unattended. [P: [scheduled tasks](https://learn.chatgpt.com/docs/automations)]
- **Memory:** off by default. Background job summarizes *idle* past chats into local files under `~/.codex`, redacts secrets, can exclude chats that touched web/MCP content, per-chat `/memories` control. [P: [memories](https://learn.chatgpt.com/docs/customization/memories)] "Computer History" (activity timeline into memory) is macOS only.
- **Skills/connectors:** reusable skills; plugins bundle skills + MCP servers. [P: [skills](https://learn.chatgpt.com/docs/build-skills), [plugins](https://learn.chatgpt.com/docs/plugins)]
- **UI:** Appshots: both Alt keys on Windows attach the frontmost window as image + available text, including text scrolled out of view. Lands in the current chat if used in the last 60 s, else a new one. [P: [Appshots](https://learn.chatgpt.com/docs/appshots)]
- **Known failures (open user reports, not vendor-confirmed):** coordinates validated in logical px but injected in physical px at 175% scaling ([#50620, 2026-10-03](https://github.com/openai/codex/issues/50620)); clicks that return success but never reach the target on dual monitors ([#54131](https://github.com/openai/codex/issues/54131)); screenshot capture timeouts on Windows 10 ([#56614](https://github.com/openai/codex/issues/56614)).

### 1c. Skydive (2026-12-14, macOS)

- **Perceive:** continuous live video of the whole desktop plus streamed audio tokens; no screenshot-request loop. OpenAI does not mention an accessibility tree for perception. [P: [OpenAI](https://openai.com/index/meet-skydive/)] Press reports it also sees background windows and connected monitors, with no redaction zones. [S: [VentureBeat](https://venturebeat.com/orchestration/openai-unveils-skydive-a-persistent-audio-visual-agent-that-controls-your-entire-computer-by-voice-in-near-realtime)]
- **Act:** click, type, scroll with its own cursor logic; often starts step 1 while you are still talking. Can draw on-screen annotations to *show* you where to click instead of doing it. [P: [OpenAI](https://openai.com/index/meet-skydive/)]
- **Speed:** OpenAI's own numbers: action response 17x (Default) and 26x (Fastest) faster than GPT-6.1 Terra computer use; OSWorld 2.1 tasks about 2 min vs 11 min at "similar accuracy". [same]
- **Model:** sources conflict. VentureBeat and [DataCamp](https://www.datacamp.com/blog/openai-skydive) say GPT-6.1 Terra; [TechCrunch](https://techcrunch.com/2026/12/14/openais-skydive-offers-high-speed-voice-controlled-computer-use/) names "Astra".
- **Approval:** no per-step approval. Real-time classifiers can block actions; actions such as sending a message or permanently deleting files get a review pause of a few seconds. TechCrunch describes the classifier as an activation probe escalating to a reasoning reviewer. Needs macOS Screen Recording + Accessibility. [P + S]
- **Long tasks:** built for short interactive sessions. At Default speed the full allowance buys about 5 h/week (Pro 100), 10 h (Pro 200), 25 h (Pro 500); Fastest gives 2.7 h. [P: [OpenAI](https://openai.com/index/meet-skydive/)]
- **Memory/privacy:** no Skydive-specific memory announced. Video and audio not retained; transcript, text screen summary and action log may be kept if flagged. [same]
- **UI that feels good:** streaming start, on-screen text replies (faster than speech), annotations, cursor-speed setting from followable to max, voice/text switch mid-session, mouse movement takes control, Esc twice or Stop ends it. [same]
- **Known failures:** DataCamp quotes the help article as warning that some actions may continue after a mouse/keyboard pause, and reports from the system card that 6 of 24 retested red-team findings still fully reproduced the harm and 2 partly did. I could not open either OpenAI document. [S: [DataCamp](https://www.datacamp.com/blog/openai-skydive)]

## 2. Anthropic: Claude Cowork and Claude computer use

Cowork and chat are being merged into one conversation ("unified Claude"); tasks start as chat and move to a cloud session when they need code or files. Dispatch is retired. [P: [Cowork docs](https://claude.com/docs/cowork), [surfaces](https://claude.com/docs/cowork/surfaces.md)]

- **Perceive:** screenshots for desktop computer use. The API tool adds a `zoom` action (region re-rendered at full resolution) and classifiers that scan returned screenshots for prompt injection. [P: [support](https://support.claude.com/en/articles/14128542-let-claude-use-your-computer), [API docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool)]
- **Act:** mouse/keyboard for apps; code and file work separately. On Windows, Cowork's local execution uses a VM (needs Virtual Machine Platform and a service installed with admin rights). [P: [Windows deploy guide](https://support.claude.com/en/articles/12622703-deploy-claude-desktop-for-windows)]
- **Choosing a method:** explicit ladder: **connector first, then browser, then screen control last.** [P: [support](https://support.claude.com/en/articles/14128542-let-claude-use-your-computer)]
- **Approval:** per-app approval, expiring after 2 h idle or 24 h. Tiers by app class: browsers and many trading apps are view-only, terminals and IDEs are click/scroll but no typing, most other apps full. Some apps blocked by default; users and admins can block more (Windows: by `.exe` name or AUMID). [P: [support](https://support.claude.com/en/articles/14128542-let-claude-use-your-computer), [admin guide](https://support.claude.com/en/articles/18483812-set-up-computer-use-for-team-and-enterprise-plans)]
- **Task-level modes:** Manual, Auto (automated safety check before most actions), Skip all. Permanent deletion in connected folders asks first by default. [P: [safety](https://support.claude.com/en/articles/13364135-use-claude-cowork-safely)]
- **Long tasks:** several tasks in parallel; cloud tasks continue with the laptop closed, phone notification when done or blocked. Scheduled tasks run in the cloud or with "Require this computer"; each run starts fresh. [P: [Cowork docs](https://claude.com/docs/cowork), [scheduled tasks](https://claude.com/docs/cowork/scheduled-tasks.md)]
- **Memory:** on by default for consumer plans; stored as separate topics written *during* chats, user-viewable and editable, periodically merged/deduplicated, superseded lines moved under History, sensitive topics off by default, per-project memory. [P: [memory](https://support.claude.com/en/articles/11817273-use-claude-s-chat-search-and-memory-to-build-on-previous-context)]
- **Skills/connectors:** skills = written procedures loaded when the task comes up; plugins bundle skills + connectors; "Record a skill" turns a narrated screen recording into a skill. [P: [Cowork docs](https://claude.com/docs/cowork), [changelog](https://claude.com/changelog/record-a-skill)]
- **UI that feels good [I]:** one input box for question or task, output as real files next to the conversation, Manual/Auto switch visible at the message box, redirect mid-task, pick up on another device.
- **Known failures and admitted limits:**
  - Computer use has no sandbox, ignores connected-folder limits, and is not covered by deletion protection. [P: [safety](https://support.claude.com/en/articles/13364135-use-claude-cowork-safely)]
  - App blocklists do not stop indirect effects through an approved app, clipboard text from a blocked app, or notifications/Start/Explorer appearing in screenshots. On Windows an app's window may belong to another process (LibreOffice: `soffice.bin`). [P: [admin guide](https://support.claude.com/en/articles/18483812-set-up-computer-use-for-team-and-enterprise-plans)]
  - "Complex, multi-step tasks sometimes need a second attempt"; screen control is slow. [P: [support](https://support.claude.com/en/articles/14128542-let-claude-use-your-computer)]
  - API guidance: the model sometimes assumes an action worked without checking, so verify with a screenshot after each step; dropdowns and scrollbars are better driven by keyboard. [P: [API docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/computer-use-tool)]
  - Windows VM startup failures are a recurring theme in user bug reports. [S, mirror of tracker: [example](https://claudeissues.com/issue/40767-bug-cowork-vm-service-not-starting-on-windows-10-after-v1-1-9493-update)]

## 3. Windows-native

### 3a. Microsoft Copilot Actions / Agent Workspace

- Agent workspace = separate Windows session under a dedicated agent account, so the agent works in parallel with the user. Off by default, admin-enabled, Insider preview. Per-agent consent for six known folders (Allow always / Ask every time / Never). Connectors are MCP servers in the Windows On-Device Registry. Microsoft names cross-prompt injection through UI elements and documents as the headline risk. [P: [Microsoft Support, last update 2025-12-05](https://support.microsoft.com/en-us/windows/ai/ai-features/experimental-agentic-features)]
- At Ignite 2026 (2026-11-17), Copilot "local actions" on Windows (find/move/rename files, **diagnose PC issues**) were still "coming soon", no date. [S: [Thurrott](https://www.thurrott.com/microsoft/343991/ignite-2026-agents-are-still-coming-to-windows-11)]
- Microsoft Execution Containers (MXC), a policy-driven containment layer the agent cannot modify, was announced GA on 2026-10-07; MicroVM backend experimental, Intune management pending, Windows 11 Home support not stated. [P: [Windows Developer Blog](https://blogs.windows.com/windowsdeveloper/2026/10/07/microsoft-execution-containers-policy-driven-containment-for-AI-agents/)] SDKs listed are Rust, .NET, Node; no Python SDK. [P: [microsoft/mxc](https://github.com/microsoft/mxc)]
- UI: the workspace can be watched, paused, stopped or taken over. [S, 2025 coverage: [windowsforum](https://windowsforum.com/threads/windows-11-agent-workspace-on-device-ai-agents-in-a-contained-session.389818/)]
- Memory and skills for the workspace: nothing verifiable found.

### 3b. UFO2 / UFO3 (Microsoft Research, open source)

- **UFO2** (Apr 2025, LTS): HostAgent decomposes, per-app AppAgents execute. Perception fuses UIA controls with OmniParser-v2 detections; action space mixes GUI and native/app APIs; speculative multi-action batches steps in one LLM call; a picture-in-picture RDP loopback desktop keeps the agent off the user's cursor. [P: [paper](https://arxiv.org/html/2504.14603v2), [README](https://github.com/microsoft/UFO)]
- Measured (same paper; 2025-era models):
  - Full UFO2 + o1: 30.5% on Windows Agent Arena, 32.7% on OSWorld-W. Low in absolute terms.
  - UIA-only vs hybrid with o1: 25.3% -> 27.9% (WAA), 24.5% -> 28.6% (OSWorld-W). With GPT-4o on OSWorld-W hybrid gave no gain (22.4% both).
  - Adding API actions on office tasks (o1): success 16.3% -> 24.5%, average steps 16.0 -> 6.6.
  - Speculative multi-action cut steps by up to 51.5% with little success change.
  - Over 62% of base-agent WAA failures were control-detection failures. LLM call about 10 s, the dominant latency; hybrid detection adds about 1 s/step.
- **UFO3 Galaxy** (Nov 2025): multi-device orchestration over a task DAG, with UFO2 as the Windows device agent. Marked active development, "non-critical workflows". Not needed for a single-laptop product. [P: [README](https://github.com/microsoft/UFO)]
- Memory/skills: retrieval over help documents and past successful trajectories (worth a few points in the paper's ablation). Approval UX is not a focus.

## 4. Side by side

| | Perception | Default action path | Approval unit | User keeps PC while it works? |
|---|---|---|---|---|
| ChatGPT CU (Windows) | screenshot + some structured reads | plugin/MCP, else GUI | per app, savable | No |
| Skydive (Mac) | live video + audio | GUI | classifier + pause on risky actions | Shares screen; mouse preempts |
| Claude CU (Windows) | screenshot + zoom | connector > browser > GUI | per app, 2 h / 24 h expiry | No (background mode is macOS) |
| MS agent workspace | not documented in detail | GUI + MCP connectors | per agent, per folder | Yes (separate session), preview |
| UFO2 | UIA + vision fused | API when available, else GUI | n/a (research) | Yes with PiP desktop |

## 5. What Updraft should borrow (ranked)

Sizes are estimates for Windows/Python on the existing guard/host/engine split: S = days, M = 2-4 weeks, L = a quarter-ish. All are proposals [I].

| # | Idea | From | Why | Size | Safety risk | Owner ask |
|---|---|---|---|---|---|---|
| 1 | **Tool ladder in the router:** native/CLI/API > UIA patterns > vision click, with the chosen rung logged and shown | Claude CU, ChatGPT CU, UFO2 | Biggest latency and success lever (UFO2: 16 -> 6.6 steps). Docker becomes `docker desktop start` ([Docker CLI](https://docs.docker.com/desktop/features/desktop-cli/)), poll `docker info`, then `docker pull` with progress; no clicking | M | Medium: shell is powerful; keep every command behind the existing gate, one Confirm card listing image names and registry | Docker; any app |
| 2 | **Read-only diagnostic skills** "Why is it slow" and "What's using my storage": typed collectors (CPU/RAM/disk/startup/thermal; folder sizes, Docker/WSL vhdx, caches) returning a ranked card with optional fix buttons | Sky typed tools; MS "diagnose PC issues" (not shipped) | High daily value, deterministic data, and Microsoft has not shipped it yet | M | Low for reading. Each fix (kill, delete, prune) is a separate Confirm; default to Recycle Bin | Lag; storage |
| 3 | **Act-then-verify with one coordinate space:** per-monitor-v2 DPI awareness, UIA/pixel post-condition after each action, "no effect" is a failure | Claude API guidance; Codex bugs #50620, #54131 | Silent misclicks are the most concrete Windows failure in the field. Add 100/150/175% and dual-monitor tests | M | Reduces risk | Any app |
| 4 | **User input preempts + hard stop in the guard process:** mouse/keys pause, Esc twice kills, queued SendInput is flushed | Skydive | Trust. OpenAI's help text reportedly admits actions can continue after a pause; Updraft's guard can do better because it owns injection | S | Reduces risk | Any app; UI |
| 5 | **Per-app grants with tiers and expiry:** view-only for browsers/finance, no typing into terminals/IDEs via GUI, 2 h idle / 24 h max, resolve by owning process of the window | Claude CU | Fewer Confirm cards for benign work without opening everything; closes "type into a terminal" bypass of the shell gate | M | Medium: a grant is broader than a per-action card; keep send/delete/buy/install always-confirm | Any app |
| 6 | **Task card UI:** plan steps, current action, which rung, elapsed time, Stop, inline Confirm; streams first feedback in under 1 s | Cowork, Skydive, Sky tabs | Most of "feels good" is visible progress and fast first response; model calls are seconds each | M | Low | Better UI |
| 7 | **"Look at this" hotkey:** frontmost window as image + UIA text (including off-screen text) attached to the command bar | Sky Skyshot, Appshots | Cheap context without the user describing anything; reuses existing UIA code | S | Low-medium: window text is untrusted input and may contain secrets; show what was attached, skip password fields | Any app; UI |
| 8 | **Editable topic memory:** local Markdown topics (preferences, app paths, projects), visible "Saved: ..." chip, edit/forget, no saves from turns that read web/screen content | Claude memory; Codex `disable_on_external_context` | Memory the owner can inspect; blocking tainted saves stops injected text becoming a persistent instruction | M | Medium-high without the taint rule | Memory |
| 9 | **Skills as files, saved from a successful run:** "save this as a skill" turns a verified trace into parameterized steps; recording a demo comes later | Claude skills / Record a skill; UFO2 experience retrieval; Sky custom tools | Repeated tasks skip planning and get faster | M (L with recording) | Medium: a skill never carries approvals; it replays through the gate, user reviews before first use | Memory; any app |
| 10 | **Batch safe actions per model call**, re-checking UIA state between them and breaking the batch on surprise | UFO2 speculative multi-action; Skydive latency focus | NIM round trips will dominate; UFO2 measured up to 51.5% fewer steps | M | Medium: never batch across a Confirm-class action | Any app |
| 11 | **Show-me mode:** click-through overlay that circles the control and says what to press, without acting | Skydive annotations | Useful when the user wants to learn or the gate blocks the action; UIA bounding rects make it easy | S-M | Very low | UI; any app |
| 12 | **Background execution in a separate session** (agent desktop), spike only | MS agent workspace, UFO2 PiP, MXC | The main thing that would let the owner keep working during GUI tasks | L | High: new session/account plumbing, Home-edition support unverified, user apps and logins do not carry over. Do not start before 1-6 | Any app |

Deliberately not on the list: continuous full-desktop video to a cloud model (Skydive). It depends on a frontier realtime stack, has no redaction, and is a large privacy surface for little gain while Updraft has UIA.

Suggested phase order [I]: 1-4 first (Docker demo, diagnostics demo, reliability, stop), then 5-8 (grants, UI, context, memory), then 9-11. Treat 12 as research.

## 6. Could not verify

- OpenAI's Skydive help-center article and system-card appendix: not opened. Pause caveat and red-team counts come from DataCamp's account of them.
- Which model powers Skydive (Terra vs Astra).
- How ChatGPT Computer Use on Windows splits work between UIA and screenshots; no official description found.
- How Claude desktop computer use is implemented on Windows below the documented behavior (capture and input APIs, any UIA use).
- Current (Dec 2026) state of the Windows agent workspace beyond Microsoft's support page, last updated 2025-12-05; no GA announcement found.
- Whether MXC or agent sessions work on Windows 11 Home (the owner's edition). Check before scoping idea 12.
- All speed figures for Skydive are vendor-run. UFO2 numbers use GPT-4o/o1 and will not transfer directly to NIM models; only the direction of the ablations should be relied on.
- Whether `docker desktop start` is available on the owner's installed Docker Desktop version; the docs page gives no minimum version. Feature-detect and fall back to launching the executable.
