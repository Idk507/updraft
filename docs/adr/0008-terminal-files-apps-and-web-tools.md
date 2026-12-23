# 0008. Terminal, file, app and web tools on the dev PC

- Status: Accepted by the owner on 2026-12-16 ("start building steps 1 to 4 and test them"), for evaluation on their
  own laptop while no test VM exists.

## Context

ADR 0006 limited Updraft to clicking and typing in allowlisted apps. The owner cannot evaluate it without the things
they would really ask for: run a command, make a folder, open VS Code, search the web. There is no VM, so whatever is
built runs on the real laptop.

## Decision

Add five tool actions next to the GUI actions. They never type into a terminal or a browser window; the host performs
them directly.

| Action | Runs without asking | Shows the Confirm card first |
| --- | --- | --- |
| `shell` (PowerShell) | one listing or reading cmdlet with plain relative arguments | every other command, with the exact text on the card |
| `make_folder`, `write_file` | a new folder, or a new `.txt .md .csv .json .py .toml .yaml .yml .log` file, inside `~/UpdraftWorkspace` | any other file type, outside that folder, overwriting a file, dot-folders |
| `open_app` | VS Code, Chrome, Notepad, Calculator, Paint, Explorer on their own; a work-folder **folder** in VS Code or Explorer | any other app, any file handed to an app, any path outside the work folder |
| `browse` | a web search, or an address the user typed in the task, in a Chrome profile of Updraft's own | any other web address |

After a task has read a web page or seen a terminal command's output, **every** further tool action needs the Confirm
card (INV-7).

Nothing is switched off for being risky; risky means "ask". The only refusals are malformed input: a command too long
to show on the card or containing characters that hide its text, and non-web addresses in `browse`.

The rules are in `shared/updraft_protocol/rules.py`. The engine applies them when planning and the host applies them
again before acting, taking the stricter verdict and writing the card text itself.

## Consequences

- An approved terminal command runs with the owner's own rights. The work folder is its starting folder, **not a
  sandbox**. A confirmed `Remove-Item` deletes for real and skips the Recycle Bin.
- Code that an approved command runs (`python x.py`) is not inspected. Approving it approves what the file does.
- Commands get the environment without variables named like keys, tokens or passwords, and key-shaped text is removed
  from output before it reaches the model (INV-9). This is filtering, not isolation: a command can read files.
- A pause, Stop or Esc twice kills a running command and everything it started (a job object). A program that an
  approved command left running and that outlived the command is not stopped.
- Searches use Bing, then DuckDuckGo if Bing asks for a human check. Updraft never answers a CAPTCHA.
- Updraft's Chrome listens for DevTools connections on a random localhost port while it is open. Its profile has none
  of the owner's logins; do not sign in to anything in it.
- Revisit before any release to other people: a real sandbox or VM for `shell`.
