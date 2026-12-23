# 0014. Separate the agent from the owner's authority

- Status: Proposed
- Date: 2026-12-21

## Context

Updraft runs commands, file tools and UI Automation as the signed-in user. [ADR 0013](0013-scope-controls.md) narrows
what gets through the gate, but the gate is pattern matching: a command it misreads has every right the owner has.
This is stage S5 of [the proposal](../proposals/scope-controls.md), a study only. No code was written and nothing was
run. Numbers in [brackets] point to the sources at the end.

Containment of commands does **not** cover clicking and typing. The host must act on the owner's windows, so for the
GUI the gate, cards and input guard stay the only controls. The file tools also run inside the host, not in a child.

## Options

| Option | Stops | Breaks | Effort | Home edition |
| --- | --- | --- | --- | --- |
| A. Write-restricted token + job object | Writing outside chosen places | Commands that save settings or app data | Medium | Yes |
| B. Low integrity | Writing to normal files; input to the owner's apps | Writing to Desktop and Documents | Medium | Yes |
| C. Own AppContainer | Files, network, other windows, credentials | Anything not granted | Large | Yes |
| D. MXC process container | Files, network, clipboard, injected input | Anything not granted | Medium | Unverified |
| E. MXC isolation session | Owner's files and desktop | GUI work, file sharing | Large | Unverified |
| F. Second local account | Owner's files, settings, saved secrets | "My files", git and SSH setup, user apps | Large | Yes |
| G. Windows agent workspace | Meant to: a separate agent account | Not usable by Updraft today | Unknown | Unverified |
| H. Windows Sandbox | Everything on the host | The owner's files and apps | - | **No** |

"Yes" for A to C and F means the pages read name no edition limit. It was not tested.

**A. Restricted token.** A normal program may start a child with a reduced token [1]. `WRITE_RESTRICTED` applies the
extra check to writes only [2], so the child still reads all the owner can read, and the network stays open.
Microsoft warns that a restricted program on the same desktop can send window messages to other programs [2]; a job
object can stop it using their window handles and clipboard [3]. Whether this also stops injected input is
unverified. No new dependency.

**B. Low integrity.** A low process cannot write to normal (medium) objects, but by default can still read them [4].
`SendInput` only reaches programs at the same or a lower level (UIPI) [5]. To let it write to a folder we would have
to mark the folder low, which opens it to every low-integrity process on the PC. Reading and network stay open.

**C. AppContainer.** Deny-by-default for files, network, credentials and other windows [6]; each folder is granted by
ACL and the launch code is ours [7]. Whether PowerShell, git and winget work inside is unverified.

**D. MXC process container.** Microsoft's open-source (MIT) containment tool; version 1.0.0 is its first stable
release [8][9]. A JSON policy sets readable and writable folders, network (both directions denied by default) and UI
(clipboard and injected input denied by default) [10][11][12]. No Python SDK: we would call `wxc-exec.exe` [8].

- Needs Windows 11 build 26100.9278, 26200.9278, 26300.9550 or 28000.2804 or later [13]. This PC is 26300; its
  revision was not checked.
- The default UI setting turns off Win32 GUI calls [12]; PowerShell may need `disable: false`. Unverified.
- Network rules work on addresses and ports, not host names [11].
- Sends required diagnostic data to Microsoft on eligible builds, with no opt-out described [8].
- Home edition is not mentioned in the pages read.

**E. MXC isolation session.** A fresh agent user in a separate session for each run [14]. It cannot limit files or
the network, and rejects UI rules [14]. A user report says it runs on Home 25H2 but UI Automation exposed little and,
for a second tester, mouse input failed [15].

**F. Second local account.** Home can add local accounts [16]. Commands would start with `CreateProcessWithLogonW`,
which needs the account's password, and Updraft must grant the account access to the window station and desktop [17].
Window messages stay within one desktop [18], so sharing ours may let it reach the owner's windows (unverified).
Giving it its own desktop or session means UI Automation and clicks no longer see the owner's apps. Creating the
account is expected to need an administrator (unverified).

**G. Agent workspace.** Real, but experimental: private preview for Windows Insiders, off by default, admin to turn
on; agents get their own accounts and ask for Desktop, Documents, Downloads and media folders [19]. No way for a
third-party app like Updraft to use it was found.

**H. Windows Sandbox.** Not supported on Home [20], and it does not contain the owner's apps or files.

## Decision

Recommended, for the owner to decide:

1. **Contain commands, not clicks.** Start with commands that run without a card: there a gate mistake is silent.
2. **Use D (MXC process container) if the experiment below passes**; otherwise A, which protects against damage but
   not against reading or sending data.
3. A command the owner approved on a card runs with the owner's rights, as now. The card is the grant.
4. Contained commands may write to `UpdraftWorkspace`, Desktop, Documents and Downloads, never to the PowerShell
   profile folders inside Documents or to Startup folders. Network is off unless the command is known to need it.
5. Not B (opens folders to other programs), not C (D does it for us), not E to H now. Look again at E or G when
   UI Automation and input work inside a separate agent session.

## First experiment

A throwaway script outside the product, about ten probes. It needs the owner's yes: it downloads a Microsoft binary
that sends diagnostic data.

1. Read the build revision (`winver`) and run the MXC probe.
2. Inside the container: start `powershell.exe -NoProfile`; write in a granted folder (must work).
3. Must fail: write to the Startup folder; read a canary file placed in `.ssh`; reach a web site with network off;
   send keys to Notepad; read a test entry in Credential Manager; read the clipboard.
4. Record which of `git status`, `git pull`, `winget list`, `docker ps` still work.
5. Time 20 runs of `Get-Date` with and without the container.

Pass: PowerShell starts, every "must fail" fails, and the median added time is under 300 ms (our proposed limit).
If it fails, repeat steps 2 to 5 with option A.

## Consequences

- A misread command can do far less. An approved script is still unrestricted, and so is GUI driving.
- Some everyday commands will fail inside the container. Do not add a card for this until step 4 shows how often.
- We take on a young dependency with a minimum Windows build. Older builds need option A or no containment, and
  Updraft must say which it has, never fall back silently.

## Safety impact

- INV-4, INV-5, INV-7: unchanged; containment is a second layer behind the gate.
- INV-2: Stop must also end the contained process and its children. Needs a test.
- INV-9: should improve with C or D; confirm with the Credential Manager probe. Not with A (expected).
- INV-10: log which commands ran contained and each refusal.
- No tests added by this ADR.

## Latency / cost impact

Unknown - measure with step 5. No model calls are added.

## Sources

Read 2026-12-21.

1. https://learn.microsoft.com/en-us/windows/win32/secauthz/restricted-tokens
2. https://learn.microsoft.com/en-us/windows/win32/api/securitybaseapi/nf-securitybaseapi-createrestrictedtoken
3. https://learn.microsoft.com/en-us/windows/win32/api/winnt/ns-winnt-jobobject_basic_ui_restrictions
4. https://learn.microsoft.com/en-us/windows/win32/secauthz/mandatory-integrity-control
5. https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput
6. https://learn.microsoft.com/en-us/windows/win32/secauthz/appcontainer-isolation
7. https://learn.microsoft.com/en-us/windows/win32/secauthz/implementing-an-appcontainer
8. https://github.com/microsoft/mxc (README)
9. https://github.com/microsoft/mxc/releases/tag/v1.0.0
10. https://learn.microsoft.com/en-us/windows/apps/develop/mxc/
11. https://github.com/microsoft/mxc/blob/main/docs/backends/process-container/networking.md
12. https://github.com/microsoft/mxc/blob/main/docs/backends/process-container/UIPolicy_Schema.md (marked draft)
13. https://github.com/microsoft/mxc/blob/main/docs/backends/process-container/os-version-support.md
14. https://github.com/microsoft/mxc/blob/main/docs/development/architecture/backends/isolation-session/oneshot.md
15. https://github.com/microsoft/mxc/issues/1705 (user reports, no maintainer answer)
16. https://support.microsoft.com/en-us/windows/manage-user-accounts-in-windows-104dc19f-6430-4b49-6a2b-e4dbd1dcdf32
17. https://learn.microsoft.com/en-us/windows/win32/api/winbase/nf-winbase-createprocesswithlogonw
18. https://learn.microsoft.com/en-us/windows/win32/winstation/desktops
19. https://support.microsoft.com/en-us/windows/experimental-agentic-features-a25ede8a-e4c2-4841-85a8-44839191dfb3
20. https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/
