# 0006. Drive mode on the dev PC, limited to allowlisted apps

- Status: Accepted (2026-12-16). Amends the development-machine part of 0003; 0003's "Watch-only by default" stands.
- Decided by: the project owner, in chat: no VM is available right now, and Updraft has to be tested end to end.

## Context

ADR 0003 allowed Drive mode only inside a Hyper-V VM. There is no VM, so the input path could not be tried at all.

## Decision

Drive mode may run on the dev PC when all of these hold:

1. Watch-only stays the default. Drive needs `--mode drive` on the command line.
2. The agent acts only on a window whose process is on the session allowlist. The default allowlist is the
   Updraft fixture app and Notepad. An empty or unreadable allowlist means no input.
3. The guard process is running (it owns `Local\UpdraftPause`), and the Stop button is reachable.
4. Every command, verdict and result is written to the local audit log.
5. Browsers, mail, chat, banking, Windows Settings, terminals, Explorer and admin tools are never added to the
   allowlist on this PC.
6. Live benchmark suites (Updraft-30, Updraft-Live, WAA-V2) still wait for a VM: their setup steps change system
   settings and files.

## Consequences

- Safety impact: no invariant changes. The allowlist is an extra deny rule in the host executor, on top of INV-1 to
  INV-12. A bug in the executor can now affect the dev PC, which is why the allowlist is checked per input event.
- Latency impact: one `GetWindowThreadProcessId` and process-name lookup per input event.
- The Claude Code hook that asks before `--mode drive` is deliberately left as it is.

Note, 2026-12-22: a Store app's window belongs to `ApplicationFrameHost.exe`. The allowlist now judges it by the app
inside the frame, so a Store app is named by its own exe (for example `calculatorapp.exe`), the blocked list covers
Settings and Windows Security, and a frame whose app cannot be told is refused.
