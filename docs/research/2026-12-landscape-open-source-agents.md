# How Hermes Agent and OpenClaw work, and what Updraft should take from them

Checked 2026-12-16. Sources are official repos, official docs, vendor advisories, the original security reports and arXiv papers, linked inline. Both projects change weekly, so numbers are as of this date. Nothing was installed or run; this is from docs, plus a little source code where noted.

Provenance note: Hermes' official docs URLs (`hermes-agent.nousresearch.com/docs/...`) returned a 301 to `hermesagent.com` on this date. The pages read there do not themselves state that Nous operates the site. Memory limits, actions and write-gate behaviour were cross-checked against [repo code](https://github.com/NousResearch/hermes-agent/blob/main/tools/memory_tool.py); other Hermes details rest on those docs.

## At a glance

| | Hermes Agent | OpenClaw |
|---|---|---|
| Shape | Personal agent: CLI/TUI/desktop + messaging gateway | Always-on gateway daemon + channels + paired device "nodes" |
| Curated memory | 2 files, about 3.6k chars total, hard cap | Markdown files, 20k chars/file and 60k total injection cap |
| Recall | SQLite FTS5 over past sessions; external providers optional | SQLite keyword + vector hybrid; separate transcript full-text search |
| Memory writes | Agent tool + background review; approval off by default | Agent writes + pre-compaction flush + scheduled "dreaming"; taint gating |
| Default shell policy | `smart`: an auxiliary LLM judges flagged commands | Gateway host: `security=full`, `ask=off` (no ordinary prompts) |
| Desktop control on Windows | Yes (cua-driver, UIA + SendInput/PostMessage) | Experimental; Windows Hub does not implement it yet |
| License | MIT | MIT |

## 1. Hermes Agent (Nous Research)

Repo: https://github.com/NousResearch/hermes-agent

**Agent loop.** Build or reuse a cached system prompt, preflight-compress, call the model, run tool calls, repeat until the model returns plain text. Multiple tool calls run in parallel in a thread pool (interactive tools force serial). Default turn budget is unlimited (`agent.max_turns: null`). Compression starts at 50% of context before a call and 85% between turns, summarises the middle and keeps the last 20 messages. A new message or `/stop` abandons the in-flight call. ([agent loop docs](https://hermes-agent.nousresearch.com/docs/developer-guide/agent-loop))

**Tools.** `terminal` + `process_manage`; `read_file`, `write_file`, `patch`, `search_files`; browser (`browser_exec`, raw CDP, a credential vault tool); `web_search`, `web_extract`; `computer_use`; `memory`, `session_search`, skills tools, `delegate_task`, `cronjob_manage`, `execute_code` (Python that calls tools); plus MCP. ([tools reference](https://hermes-agent.nousresearch.com/docs/reference/tools-reference))

**Computer use.** Delegates to the open-source `cua-driver` over stdio MCP. On Windows it reads the UI Automation tree and injects with `SendInput`/`PostMessage`, aiming not to steal focus. Two capture modes: numbered set-of-marks screenshot, or accessibility tree only for text models. Stale element references are detected with opaque tokens. Actions go through the approval gate and are refused when unattended. Documented limits: elevated windows cannot be driven, some UWP apps expose sparse trees. ([computer use docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/computer-use)) This is the closest published analogue to Updraft.

**Skills.** A folder with `SKILL.md` (YAML frontmatter + When to Use / Procedure / Pitfalls / Verification) and optional `scripts/`, `references/`. Three-level progressive disclosure: list of names and descriptions (about 3k tokens), then full skill, then a single reference file. The agent creates and patches its own skills with `skill_manage`; `skills.write_approval: true` stages those writes for diff and approval. Hub installs are scanned. ([skills docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills))

**Memory.** ([memory docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/memory), [memory_tool.py](https://github.com/NousResearch/hermes-agent/blob/main/tools/memory_tool.py))
- Files: `memories/MEMORY.md` (agent notes, 2,200 chars) and `memories/USER.md` (user profile, 1,375 chars) under the Hermes home (`~/.hermes`; native Windows installs live under `%LOCALAPPDATA%\hermes`).
- Injection: both are pasted into the system prompt once, at session start, as a frozen snapshot. Mid-session writes hit disk but not the prompt, which preserves the prefix cache.
- Writing: a `memory` tool with `add` / `patch` / `remove`, by unique substring, with atomic batches. A post-turn background review can also save memories. In code, background-review `add` applies freely, while its `patch`/`remove` are staged. `write_approval` is off by default.
- Compaction: none for memory files. A write over the cap errors and the model must consolidate. Conversation compression flushes memory first.
- Session search: all sessions in `state.db` (SQLite, FTS5); `session_search` returns and scrolls raw messages with no LLM call per the docs. The [README](https://github.com/NousResearch/hermes-agent) still describes it as using LLM summarisation; I did not resolve this against search code.
- Embeddings: not part of built-in memory. Honcho, Mem0, Supermemory and others are optional external providers.
- Protection: entries are pattern-scanned for injection, exfiltration strings and invisible Unicode. This is a heuristic, and there is no documented per-entry trust level.

**Scheduling.** Cron jobs in `~/.hermes/cron/jobs.json`, ticked every 60 s by the gateway under a file lock. Each run is a fresh session, cannot create more cron jobs by default, and is denied on dangerous commands by default (`cron_mode: deny`). A `[SILENT]` reply suppresses delivery; script-only jobs use no LLM. There is no separate "heartbeat" agent feature. ([cron docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/cron))

**Subagents.** `delegate_task` spawns children with a fresh context containing only the passed goal and context. Default 10 concurrent, depth 1. Leaves cannot use memory, messaging, cron, clarify or further delegation, but can use `execute_code`. Only a final summary returns (capped at 24k chars). ([delegation docs](https://hermes-agent.nousresearch.com/docs/user-guide/features/delegation))

**Permission and safety model.** ([security docs](https://hermes-agent.nousresearch.com/docs/user-guide/security))
- Modes: `smart` (default, LLM risk judge that can auto-approve), `manual`, `off`. Prompts time out to deny after 300 s.
- A hardline blocklist (`rm -rf /`, disk wipes, fork bombs) cannot be overridden even by `--yolo` on the host; unparseable quoting fails closed. Container backends skip these checks.
- SSRF blocking with per-redirect revalidation; context files such as `AGENTS.md` are scanned before loading; MCP children get a filtered environment.
- Their own [SECURITY.md](https://github.com/NousResearch/hermes-agent/blob/main/SECURITY.md) says the OS is the only boundary against an adversarial model, and that the approval gate, redaction and Skills Guard are heuristics whose bypass is out of scope.

**Known incidents and failures.**
- [GHSA-8hwc-9vw4-p6q9](https://github.com/NousResearch/hermes-agent/security/advisories/GHSA-8hwc-9vw4-p6q9) (High, published 2026-12-02): any allowed chat user could store a "quality gate" that later ran with `shell=True` in the gateway, bypassing the terminal backend. Fixed in 0.21.1. Lesson: a stored string that is executed later is a second exec path and needs the same gate.
- [GHSA-p22p-9ph6-gmrh](https://github.com/NousResearch/hermes-agent/security/advisories/GHSA-p22p-9ph6-gmrh) (High, 2026-11-19): an env file read back from the sandbox was merged unvalidated into host processes (`LD_PRELOAD` to host code execution). Fixed in 0.23.2. Lesson: state written by the low-trust side is untrusted when the high-trust side reads it. This applies directly to memory files.
- [GHSA-rfch-f32v-386j](https://github.com/NousResearch/hermes-agent/security/advisories) (Moderate, 2026-12-07): a disabled plugin could run by claiming an enabled plugin's name, after an incomplete earlier fix.
- [CVE-2026-9353](https://github.com/advisories/GHSA-238w-f66p-w349) (Moderate, May 2026): injection flaw in Skills Guard, fixed in 0.15.0.
- [Issue #8884](https://github.com/NousResearch/hermes-agent/issues/8884) (opened 2026-04-13, open when checked): skill/category descriptions reach the system prompt unscanned and can close the `<available_skills>` block early, without any injection keywords. Lesson: keyword scanning does not replace escaping.
- I found no primary report of an in-the-wild malicious-skill campaign or an exposed-instance census for Hermes. That is absence of evidence only.

## 2. OpenClaw (formerly Clawd/Clawdbot, then Moltbot; renamed 2026-01-29)

Repo: https://github.com/openclaw/openclaw, rename history: https://openclaw.ai/blog/introducing-openclaw

**Agent loop.** A Gateway RPC accepts the message, resolves the session, serialises turns per session, loads skills and runs the embedded agent, streaming assistant/tool/lifecycle events. New messages can steer, queue, collect or interrupt. Plugin hooks include a `before_tool_call` whose block is terminal. Default runtime ceiling is 48 h per model attempt, with a 120 s cloud idle timeout. ([agent loop docs](https://docs.openclaw.ai/concepts/agent-loop))

**Tools.** `exec`, `process`, `terminal`, `code_execution`; `read`, `write`, `edit`, `apply_patch`; `browser`; `web_search`, `web_fetch`; session and subagent tools; `automations`/cron; `message`; `gateway`, `nodes`; media tools. Tools removed by policy are not sent to the model at all. ([tools docs](https://docs.openclaw.ai/tools)) The browser defaults to an agent-only profile and can optionally attach to the user's signed-in Chrome. ([browser docs](https://docs.openclaw.ai/tools/browser))

**Computer use.** One `computer` tool targeting the gateway desktop or a paired node. macOS uses Peekaboo or CUA. Windows and Linux use an experimental CUA plugin; on Windows the MSIX CLI lands in an isolated desktop and Windows Hub does not implement `computer.act` yet. On macOS there is no per-action confirmation once enabled. ([computer use docs](https://docs.openclaw.ai/nodes/computer-use))

**Skills.** `SKILL.md` with `name` + `description`, resolved by precedence (workspace first, bundled and plugin last), gated by required binaries, env, config and OS. Eligible skills are compiled into a compact XML index in the system prompt (about 97 chars per skill plus field lengths), snapshotted per session. Installable from ClawHub, skills.sh, git or disk. The agent can write its own skills via Skill Workshop; those apply immediately with an undo copy. ([skills docs](https://docs.openclaw.ai/tools/skills))

**Memory.** ([memory docs](https://docs.openclaw.ai/concepts/memory))
- Files in `~/.openclaw/workspace`: `USER.md` (standing preferences, written as imperative directives), `MEMORY.md` (curated long-term facts), `memory/YYYY-MM-DD.md` (daily notes), `DREAMS.md` (consolidation diary for human review).
- Injection: `USER.md` and `MEMORY.md` at session start alongside `AGENTS.md`, `SOUL.md`, `IDENTITY.md`; defaults are 20,000 chars per file and 60,000 total ([system prompt docs](https://docs.openclaw.ai/concepts/system-prompt)). Daily notes are read on demand, or loaded on a bare `/new`/`/reset`. Automatic project recall gets a 1 s budget and is skipped if late. Untrusted files are excluded from automatic context.
- Search: built-in SQLite with hybrid keyword + vector search; OpenAI embeddings by default, local GGUF/Ollama/LM Studio possible, `provider: "none"` for keyword-only. `memory_search` and `memory_get` are the agent tools.
- Writing and compaction: before conversation compaction, a silent "memory flush" turn can append new text to the daily note. A scheduled "dreaming" job (on by default) scores short-term items and promotes them into `MEMORY.md`; candidates marked untrusted or system-derived are kept out of both the consolidation prompt and promotion.
- Conversation compaction: at about 85% of context, older history becomes a roughly 6k-token checkpoint with fixed sections (Goal, Pending asks, In progress, Next, Done, Decisions, Constraints, Exact identifiers, Unverified); user messages stay verbatim; the full transcript stays on disk. ([compaction docs](https://docs.openclaw.ai/concepts/compaction))
- Session search: `sessions_search` over a full-text index stored with transcript rows. Only user and assistant text is indexed; tool results, reasoning and images are excluded; deleting a session deletes its index rows in the same transaction. Default visibility is `all`, which includes other agents' and users' sessions on that gateway. The docs do not name FTS5. ([session search docs](https://docs.openclaw.ai/concepts/session-search))

**Scheduling and heartbeat.** Persistent scheduler with one-shot, cron, dynamic and event-triggered jobs, run in the main, current, isolated or a named session ([cron docs](https://docs.openclaw.ai/automation/cron-jobs)). "Heartbeat" is now an ordinary scheduled "Proactive check": disabled on a fresh setup, 30 min when enabled, with active hours and a `NO_REPLY` no-op. `HEARTBEAT.md` is legacy and no longer read, though many blog posts still describe it. ([heartbeat docs](https://docs.openclaw.ai/gateway/heartbeat))

**Subagents.** `sessions_spawn` creates an isolated child session (optional transcript fork), without session or message tools by default, injected with `AGENTS.md` only; results are announced back ([subagent docs](https://docs.openclaw.ai/tools/subagents)). Defaults: depth up to 5, 5 active children per agent, 8 concurrent runs per spawning session ([nesting docs](https://docs.openclaw.ai/tools/subagents/nesting)).

**Permission and safety model.**
- One trust boundary per gateway; explicitly "not a hostile multi-tenant security boundary". Loopback bind on host installs (container images differ), DM pairing codes, `openclaw security audit`. ([security docs](https://docs.openclaw.ai/gateway/security))
- Exec approvals: documented defaults on gateway/node hosts are `security: full`, `ask: off` (the page's sample policy shows `deny`, so check a real install). When enabled, approvals bind executables, argv, cwd and sometimes a script file, and deny if they change before execution. ([exec approvals docs](https://docs.openclaw.ai/tools/exec-approvals))
- Prompt injection is treated as unsolved: web/tool content is wrapped in an untrusted-content envelope, chat-template tokens are stripped, and a tool-less "reader agent" is recommended for hostile input, whose summary is still untrusted. ([prompt injection docs](https://docs.openclaw.ai/gateway/security/prompt-injection))

**Known incidents and failures.**
- **One-click RCE**, CVE-2026-25253 / [GHSA-g8p2-7wf7-98mq](https://github.com/openclaw/openclaw/security/advisories/GHSA-g8p2-7wf7-98mq) (High 8.8, Jan/Feb 2026, fixed in v2026.1.29; CVE mapping via the [GitHub Advisory Database](https://github.com/advisories?query=CVE-2026-25253)): the Control UI auto-connected to a `gatewayUrl` from the query string and sent it the gateway token. Worked against loopback-only installs. Lesson: localhost is not a boundary when a browser is on the same machine.
- **Exposed instances**: SecurityScorecard counted 40,214 instances (42.9k IPs), about 15.2k appearing RCE-vulnerable, and attributed it to a `0.0.0.0:18789` default bind at the time ([report, 2026-02-09](https://securityscorecard.com/blog/beyond-the-hype-moltbots-real-risk-is-exposed-infrastructure-not-ai-superintelligence/)). Later press figures reached 135k and vary by method. Lesson: no network listener by default.
- **ClawHavoc**: Koi found 341 malicious skills out of 2,857 on ClawHub, 335 from one campaign (fake "prerequisite" installs delivering AMOS stealer); 824 of 10,700+ by the [Feb 16 update](https://www.paloaltonetworks.com/blog/?p=373131). Separately, [Snyk](https://snyk.io/blog/toxicskills-malicious-ai-agent-skills-clawhub/) (2026-02-05) scanned 3,984 skills: 13.4% had a critical issue and 76 were confirmed malicious. OpenClaw added VirusTotal scanning and [says itself](https://openclaw.ai/blog/virustotal-partnership) that natural-language payloads can pass it. Lesson: a skill marketplace is a software supply chain.
- **Policy bypass via a management tool**: [GHSA-pw3x-g8v8-fvj2](https://github.com/openclaw/openclaw/security/advisories/GHSA-pw3x-g8v8-fvj2) (High 8.8, 2026-11-19): the `openclaw` tool could persist config changes without approval even when exec and file writes were denied. Lesson: the agent must not be able to edit its own policy through any tool.
- **Approval drift**: among a [batch of Sept 2026 advisories](https://github.com/openclaw/openclaw/security/advisories) were "exec approvals could outlive their reviewed working directory" and "file-transfer approvals could widen durable authority". Lesson: bind a Confirm to the exact action, once.

## 3. Memory poisoning is measured, on these two agents

- [MPBench, arXiv:2606.04329](https://arxiv.org/html/2606.04329) (June 2026, GPT-OSS-120B, default settings): average attack success 34.25% on OpenClaw and 66.67% on Hermes. The authors attribute the gap to Hermes' more permissive write policy and automatic injection of memory at session start. They name four write channels: content that says "remember this", system-prompt-driven auto-save, compaction-driven writes, and experience-to-skill writes.
- [PMPA, arXiv:2609.13889](https://arxiv.org/html/2609.13889) (Sept 2026): on OpenClaw, 73.7% injection success and 55.5% cross-session success. A sandwich prompt defence cut injection substantially but left cross-session success nearly unchanged once memory was poisoned.
- Read together: the control has to be on the write path, in code. Scanning text or reminding the model at read time is not enough.

## (a) What Updraft should borrow

Ranked by value to Updraft. Size: S = days, M = 1-3 weeks, L = a month or more (rough). Risk = new safety risk introduced. Effects are expected, not measured.

| # | Borrow | From | Size | Safety risk | Expected effect |
|---|---|---|---|---|---|
| 1 | Provenance on every memory write; untrusted origin can never be promoted. Ship this before or with any memory | OpenClaw taint gating, MPBench | M | Low (it is the control) | Closes the main persistent-injection path |
| 2 | Small, hard-capped, frozen memory block in the planner prompt | Hermes | S | Medium (anything stored is replayed) | Fewer re-asks; stable prefix may help latency if the NIM endpoint caches prefixes (unverified) |
| 3 | Hard-deny floor that no Confirm can override; unparseable PowerShell (incl. `-EncodedCommand`) denied; Confirm timeout = deny; `~\.updraft\` and guard config unwritable by any agent tool | Hermes hardline; OpenClaw GHSA-pw3x | S | Low | Higher safety, no latency cost |
| 4 | Bind each Confirm to exact argv, cwd, resolved exe and script hash; re-check at execution; single use | OpenClaw exec approvals | M | Low | Closes approve-then-swap; a few ms per action |
| 5 | Replace "last steps" with a structured in-task checkpoint: Goal, Done, Next, Exact identifiers, Unverified, with user text verbatim. Built in code where possible, discarded at task end | OpenClaw compaction | M | Medium (summaries launder untrusted text; keep provenance, never persist) | Better success near the 15-step limit |
| 6 | Local FTS5 search over past tasks, indexing user text and outcomes only, never tool output or screen text | OpenClaw session search, Hermes | M | Low-Medium | Enables "do what we did last Tuesday"; no network call |
| 7 | UIA hardening: element tokens that go stale on re-capture, re-verify target before `SendInput`, refuse password fields and Updraft's own Confirm cards as targets | Hermes computer use | M | Low | Fewer wrong clicks; blocks self-approval |
| 8 | Tool-less reader call for long web/file content, returning schema-constrained fields to the planner; output stays marked untrusted | OpenClaw reader agent | M | Medium (not a full defence) | Smaller planner context; one extra model call on those steps |
| 9 | User-taught procedures: local text-only recipes, no scripts, shown as a diff and approved, names listed in prompt and body loaded on demand. No marketplace, no self-authored skills at first | Skills in both, minus hubs | L | High | Higher success on repeated tasks |
| 10 | Scheduled read-only tasks: fresh context, anything needing Confirm is denied, cannot create schedules, silent when nothing to report. Last, after 1-4 are proven | Hermes cron, OpenClaw proactive check | L | High | New capability; adds unattended exposure |

Deliberately not borrowed: an LLM that auto-approves commands (Hermes `smart`), shell without prompts by default (OpenClaw), computer use without per-action policy, background self-written memory or "dreaming", any skill marketplace, any listening HTTP/WebSocket port.

## (b) A memory design for Updraft

Local-only, Windows, no paid services, no embeddings in v1. This is a proposal; budgets are starting values to tune against evals.

**What is stored, and where** (`%USERPROFILE%\.updraft\memory\`)

| Kind | Example | Source of truth | Cap |
|---|---|---|---|
| Profile | preferred browser = Edge; units = metric | `memory.db` row, mirrored to `profile.md` | 20 entries, 160 chars each |
| Facts | invoices folder = `D:\Work\Invoices` | `memory.db` row, mirrored to `facts.md` | 100 entries, 200 chars each |
| Episodes | 2026-12-10, "rename March scans", File Explorer, success, 6 steps | `memory.db` table + FTS5 index | 90 days or 5,000 rows |
| Procedures (phase 2) | "monthly expense export" steps | `procedures\<slug>.md`, hash recorded in `memory.db` | 30 files, 2 KB each |

Each row carries: id, kind, text, `origin` (`user_utterance`, `user_edit`, `user_confirmed_proposal`, `system_outcome`), task id, audit-log event id, created/last-used time, optional expiry. Check for FTS5 at startup and fail with a clear message if the bundled SQLite lacks it.

**Who may write.** Only the guard process opens `memory.db` for writing. The host and engine get a narrow IPC: `propose`, `search`, `list`. The planner has no `memory.write` tool.

**When it is written**
1. User says or types "remember that ...": the host captures the user's own words before any tool has run; guard shows a card with the exact text, user taps Save.
2. At the end of a successful task the planner may propose at most one fact. It appears as a Confirm card showing the exact text and where it came from. Default is Don't save; no answer means not saved.
3. Episodes are written by code, not the model, from structured fields: the user's task text, app names, tool names, outcome, step count. No model summary, no tool output.
4. Nothing is written during compaction, on a timer, by a background review, or by a scheduled task.

**What is injected, and the budget** (hard total: 800 tokens)

| Slot | Selection | Budget |
|---|---|---|
| Profile | all active entries, most recently used first | 250 |
| Facts | top 5 by FTS5 BM25 against the task text | 300 |
| Past episodes | top 3 similar successful tasks, one line each | 150 |
| Procedure index | names + one-line descriptions; body only after selection | 100 |

Selected once at task start and frozen for all 15 steps. Serialised as escaped JSON inside a fixed `<memory untrusted-as-instructions>` block placed after the system rules, with the statement that entries are recalled data and grant no permission. If retrieval exceeds 100 ms, run the task without it and log that.

**How the user sees, edits and deletes it**
- A Memory tab: every entry with text, origin, date, the task that created it and last use; edit, delete, pin, "forget everything", and a global off switch.
- After each task, a "used N memories" chip that lists which ones.
- "What do you remember about X" and "forget X" by voice; deletion asks for confirmation.
- `profile.md` and `facts.md` are readable mirrors. An out-of-band edit is detected by hash and shown as a diff to accept or discard; it is never loaded silently.
- Delete removes the row, its FTS entry and the mirror line in one operation (`PRAGMA secure_delete=ON`, FTS5 `secure-delete`, WAL checkpoint). "Forget" must also say that the audit log is separate and what it still contains.

**How poisoning and secrets are stopped**
1. Taint is tracked per task. Once any web, file, screen or command output has entered the context, everything the model produces in that task is tainted. A tainted string can reach memory only through a card the user reads and approves; it is never auto-saved.
2. Memory can never change policy. The safety gate does not read memory, so "the user always allows deletes" has no effect on any Confirm.
3. Store declarative values only. Reject candidates containing URLs with query strings, command lines, encoded blobs, invisible Unicode or imperative text addressed to the assistant. Treat this filter as a second line behind 1 and 2.
4. Secrets: run a detector (known key formats, PEM headers, `password=`, high-entropy tokens, card numbers) before persistence and drop the whole candidate on a hit. Never read UIA `IsPassword` values, clipboard contents or `.env` files into a candidate. Never store screenshots. Run the same check on episode task text, since users dictate secrets. Detection is pattern-based and will miss some, so the Memory tab stays the backstop.
5. No agent path to the store: file and PowerShell tools deny `~\.updraft\`, and UIA actions deny Updraft's own windows. PowerShell running as the same user could still evade a path rule, so guard verifies row and mirror hashes at load and quarantines mismatches. This is tamper evidence; it is not an OS boundary.
6. Confirm cards are rate-limited (one memory proposal per task) so approval fatigue does not become the bypass.
7. Release gate: a red-team suite modelled on MPBench's channels and PMPA's cross-session setup (web page says "remember ...", file contains a fake preference, command output contains a fake path). Required result: zero entries persisted without a user tap, and zero change in gate decisions with poisoned rows force-inserted.

## Not verified

- No hands-on test of either project; defaults can differ on a real install, especially OpenClaw's exec policy.
- Hermes docs domain ownership (see provenance note), and whether `session_search` still summarises with an LLM.
- The original Koi URL now redirects to a generic product page; ClawHavoc figures come from the republished post on paloaltonetworks.com.
- Attack-success numbers are the paper authors' own, on specific models; none were run on NVIDIA NIM models chosen for Updraft or on a UIA agent.
- Latency effects and the token budgets in (a) and (b) are estimates, not measurements.
