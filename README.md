# Updraft: Claude Code project kit

Everything Claude Code needs to build Updraft (a Windows-native, Skydive-class computer-use agent)
with you: project memory, rules, skills, hooks, subagents, MCP servers and the specs they refer to.
**All Python** (no C# needed), **NVIDIA NIM** as the default model provider, PowerShell commands on Windows 10/11.

## What's in the kit

| Path | What it is | What it does for you |
| --- | --- | --- |
| `CLAUDE.md` | Project memory, loaded every session | Architecture rules, commands, conventions, which helper to use |
| `docs/safety-invariants.md` | 12 non-negotiables, imported into `CLAUDE.md` | Claude sees them in every session |
| `.claude/rules/*.md` | Path-scoped rules | Windows host, engine, protocol, safety-critical and bench rules load only for matching files |
| `.claude/settings.json` | Permissions, env, hooks | Allows uv test/lint commands, asks before pushes and runs, denies secrets and destructive commands |
| `.claude/hooks/*.py` | 7 Python hooks (exec form, no shell needed) | See "Hooks" below |
| `.claude/agents/*.md` | 12 subagents | Specialists with their own context and tool limits |
| `.claude/skills/*/SKILL.md` | 15 skills (`/name` commands) | Phase kickoff, gate check, NIM check, protocol change, interop, safety rule, ... |
| `.mcp.json` | Project MCP servers | Microsoft Learn docs, Context7 library docs, GitHub |
| `docs/` | PRD, architecture, roadmap, status, protocol v1, NIM notes, threat model, benchmark spec, gap analysis, ADRs | The specs the skills and agents read |
| `pyproject.toml`, `shared/`, `host/`, `engine/` | uv workspace with three packages | Dependencies, ruff, mypy, pytest config |
| `engine/config.example.toml` | Model lanes (NIM by default) | Copied to `engine/config.toml` by bootstrap |
| `scripts/bootstrap.ps1` | One-time setup | Creates package folders, installs everything with uv |

## Architecture in one picture

```text
guard process (hooks, Esc x2, pause event)  ->  host process (capture, UIA, input, overlay, UI)
                                                      <->  protocol v1 (local WebSocket)  <->
                                               engine process (planner, safety, NIM models)
```

The guard runs alone so the pause path never waits on the host's busy Python threads (see ADR 0004).

## Setup (about 15 minutes)

1. Install prerequisites (PowerShell):

   ```powershell
   winget install astral-sh.uv
   winget install Python.Python.3.12
   winget install Git.Git
   ```

   Then turn off the Microsoft Store alias for `python.exe` (Settings > Apps > Advanced app settings >
   App execution aliases). The hooks call `python` directly.

2. Install Claude Code by following https://code.claude.com/docs/en/setup.

3. Get an NVIDIA API key at https://build.nvidia.com/settings and store it as a user environment variable:

   ```powershell
   setx NVIDIA_API_KEY "nvapi-..."
   ```

   Open a new terminal afterwards. Never paste the key into Claude; the prompt hook blocks it anyway.

4. Create the repo from this kit:

   ```powershell
   Expand-Archive updraft-claude-code-kit.zip -DestinationPath C:\dev
   cd C:\dev\updraft
   git init
   ./scripts/bootstrap.ps1
   git add . ; git commit -m "chore: bootstrap Updraft with Claude Code kit"
   ```

5. Optional MCP credentials: `setx GITHUB_PAT "<token>"` and `setx CONTEXT7_API_KEY "<key>"`.
   Without `GITHUB_PAT`, remove the `github` entry from `.mcp.json` or decline it when prompted.

6. Start Claude Code in the repo root: `claude`. Approve the project MCP servers. Check `/mcp`, `/hooks`
   (7 hooks), `/agents` (12 subagents), and type `/` to see the skills.

7. Paste the kickoff prompt below.

## Kickoff prompt (paste this into Claude Code)

```text
We're starting Updraft, a Windows-native, Skydive-style computer-use agent. Read CLAUDE.md first, then
docs/PRD.md, docs/ARCHITECTURE.md, docs/ROADMAP.md, docs/models/nvidia-nim.md and docs/adr/0004 and 0005.

Context about me: I'm on Windows, strong in Python, new to Windows internals. The whole project is
Python (no C#). I use NVIDIA NIM for models; my key is in the NVIDIA_API_KEY environment variable.

Today's goal is Phase 1 (foundations and benchmark). Do this in order and stop after each step so I
can review:

1. Summarise in 10 bullets what you understood about the architecture and the safety invariants, and
   list anything in the docs that looks inconsistent or unclear. Don't change files yet.
2. Run /nim-check. Recommend NIM models for the planner, decide and ground lanes based on image support
   and time to first token from my machine, and update engine/config.toml only after I agree.
3. Run /phase-kickoff 1 and show me the first three tasks.
4. Start the first task: a Windows.Graphics.Capture spike in host/updraft_host/capture using the
   windows-capture library that logs frames per second and CPU use for 30 seconds. Write one file at a
   time, explain any Windows-specific code in plain words, and add tests.

Rules: Watch-only mode on this PC (never Drive mode, never live benchmarks outside the VM). Ask before
adding dependencies. Use the win32-interop-expert subagent for Windows API questions and run
safety-reviewer before finishing anything that touches guard, input, overlay, capture or safety.
```

## Hooks

| Event | Script | Behaviour |
| --- | --- | --- |
| SessionStart | `session_context.py` | Injects `docs/STATUS.md`, git branch and dev-safety reminders |
| UserPromptSubmit | `prompt_secret_guard.py` | Blocks prompts containing API keys (NVIDIA, OpenAI, Anthropic, Google, GitHub) or private keys |
| PreToolUse (Bash, PowerShell) | `guard_shell.py` | Denies destructive, download-and-execute, registry and secret-reading commands; asks before Drive mode or live benchmarks outside the VM |
| PreToolUse (Edit, Write) | `protect_files.py` | Denies edits to secrets; asks before edits to Claude's guardrails, the safety invariants, or protocol files |
| PostToolUse (Edit, Write) | `format_on_edit.py` | ruff format and fix; returns remaining lint issues to Claude |
| PostToolUse (Edit, Write) | `flag_safety_edits.py` | Reminds Claude of the invariants and the `safety-reviewer` step after safety-critical edits |
| Stop | `verify_on_stop.py` | If safety-critical files changed, runs the safety suites and keeps Claude working until they pass |
| Notification | PowerShell message box | Alerts you when Claude needs input |

Test a hook by hand:

```powershell
'{"tool_input":{"command":"git push --force origin main"}}' | python .claude/hooks/guard_shell.py
'{"tool_input":{"file_path":".env"}}' | python .claude/hooks/protect_files.py
```

## Subagents

| Agent | Model | Use for |
| --- | --- | --- |
| `win32-interop-expert` | opus | Windows APIs from Python (ctypes, pywin32, comtypes, WinRT); explains Windows concepts |
| `uia-grounding-engineer` | sonnet | UIA, OCR, zoom search, vision grounding with NIM |
| `agent-engine-architect` | opus | Planner, speculator, router, skills design and review |
| `realtime-voice-engineer` | sonnet | Mic capture, VAD, Riva streaming ASR, barge-in |
| `safety-reviewer` | opus, read-only | Reviews diffs against INV-1 to INV-12 |
| `prompt-injection-red-teamer` | opus | Writes injection and misuse scenarios |
| `protocol-guardian` | sonnet, read-only | Checks spec, shared models, fixtures and tests agree |
| `test-runner` | haiku | Runs suites, returns short failure summaries |
| `benchmark-analyst` | sonnet | Bench reports and gate tables |
| `research-scout` | sonnet | Current papers and API docs |
| `agent-evaluator` | inherited | Runs task evals and checks the phase gate |
| `ui-designer` | inherited | Designs and reviews the PySide6 UI |

These model names pick which Claude model runs each subagent inside Claude Code. They are separate from
the NIM models Updraft itself calls at runtime.

## Skills

`/phase-kickoff`, `/gate-check`, `/nim-check`, `/new-protocol-message`, `/add-win32-interop`,
`/add-uia-action`, `/add-model-provider`, `/add-safety-rule`, `/add-benchmark-task`, `/latency-report`,
`/write-adr`, `/red-team-injection`, `/adlc`, `/gui-quality`, `/ui-design`.

## Optional: drive a test VM through Windows-MCP

For exploratory testing inside the Hyper-V VM only (never on your host), add Windows-MCP with local scope there:

```powershell
claude mcp add --transport stdio windows-mcp -- uvx windows-mcp serve
```

## Keeping it current

Claude Code's hook events, skill and subagent fields, and NIM's model catalog change over time. If
something does not load, run `claude --debug` and compare with https://code.claude.com/docs/en/hooks.md,
https://code.claude.com/docs/en/skills.md and https://code.claude.com/docs/en/sub-agents.md; re-run
`/nim-check` when a NIM model disappears.
