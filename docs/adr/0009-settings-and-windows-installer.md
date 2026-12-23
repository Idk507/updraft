# ADR 0009: Settings window, API key storage and the Windows installer

- Status: Accepted (2026-12-16)

## Context

Updraft ran only from source: `run.ps1`, a Python environment and an `NVIDIA_API_KEY` environment variable. The owner
wants to double-click it, and to give it to people who do not have Python.

## Decision

- **Key:** entered in a Settings window and kept in Windows Credential Manager (`keyring`). At startup the host takes
  `NVIDIA_API_KEY` out of its own environment; only the engine and the key-check child process get the key (INV-9).
- **Mode:** "Only suggest" or "Do things for me", in `~/.updraft/settings.json`. Anything unreadable means Watch-only.
  A `--mode` flag beats the file. Saving restarts Updraft.
- **One instance:** a lock file, plus a local pipe that accepts two words from a later launch: `show`, `settings`.
- **Packaging:** PyInstaller one-folder build with two programs: `Updraft.exe` (windowed app) and `UpdraftWorker.exe`
  (guard, engine, key check). One-folder, not one-file: it starts faster and antivirus flags it less.
- **Installer:** Inno Setup, per user, no administrator rights. `packaging/build.ps1` builds both.

## Options not taken

- One-file .exe: unpacks itself to a temp folder on every start.
- MSIX: needs signing to install at all, and its file and registry virtualisation gets in the way of an agent.
- Briefcase / Nuitka: more work for no gain at this size.

## Consequences

- The installer is not code-signed, so SmartScreen warns on other people's PCs until it is.
- A terminal command the user approves runs as the user and could read Credential Manager, as it could read the
  environment variable before. A deny rule for this is listed in the next-phase plan.
