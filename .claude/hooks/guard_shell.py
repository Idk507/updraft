"""PreToolUse guard for Bash and PowerShell commands.

Denies destructive or exfiltrating commands, and asks before anything that would let the Updraft
agent drive the real mouse on the developer's host (Drive mode, live benchmarks outside the VM).
"""

from __future__ import annotations

import re

from _common import first_match, pre_tool_decision, read_input

DENY: list[tuple[str, str]] = [
    # Destructive file operations outside build folders.
    (r"\brm\s+-[a-z]*r[a-z]*f|\brm\s+-[a-z]*f[a-z]*r", "Recursive force delete is blocked. Delete specific build outputs instead."),
    (r"\b(del|erase)\s+(/[a-z]\s+)*/s\b", "del /s is blocked. Delete specific files instead."),
    (r"\b(rd|rmdir)\s+(/[a-z]\s+)*/s\b", "rd /s is blocked. Delete specific build outputs instead."),
    (r"\bformat(\.com)?\s+[a-z]:", "Formatting a drive is blocked."),
    (r"\b(diskpart|bcdedit|vssadmin|cipher\s+/w)\b", "System disk and boot tools are blocked."),
    # Git history destruction.
    (r"\bgit\s+push\b.*(--force\b|--force-with-lease\b|\s-f\b)", "Force-push is blocked. Push normally or ask the user."),
    (r"\bgit\s+reset\s+--hard\b", "git reset --hard is blocked. Use git stash or a new branch."),
    (r"\bgit\s+clean\s+-[a-z]*f", "git clean -f is blocked. Remove specific files instead."),
    # Download-and-execute and arbitrary code from the network.
    (r"(iwr|irm|invoke-webrequest|invoke-restmethod|curl|wget)\b.*\|\s*(iex|invoke-expression|sh|bash|python|pwsh|powershell)\b",
     "Piping a download into an interpreter is blocked."),
    (r"\b(iex|invoke-expression)\b", "Invoke-Expression is blocked. Run the script file directly."),
    (r"-encodedcommand\b|\s-enc\s", "Encoded PowerShell commands are blocked."),
    # System configuration.
    (r"\breg(\.exe)?\s+(add|delete|import)\b", "Registry writes are blocked."),
    (r"\b(set-itemproperty|new-itemproperty|remove-itemproperty)\b.*\bhk(lm|cu|cr|u)\b", "Registry writes are blocked."),
    (r"\bset-executionpolicy\b", "Changing the execution policy is blocked."),
    (r"\b(stop-computer|restart-computer|shutdown(\.exe)?\s+/[srp])\b", "Shutdown and restart are blocked."),
    # Secrets.
    (r"(\btype\b|\bcat\b|get-content|\bgc\b|\bmore\b|select-string|\bsls\b).*(\.env\b|\.pfx\b|\.pem\b|\.key\b|secrets[\\/])",
     "Reading secret files is blocked (INV-9)."),
    (r"\bcmdkey\s+/list\b|get-storedcredential|credentialmanager", "Reading stored credentials is blocked (INV-9)."),
]

# Removing folders recursively is fine only for build outputs.
SAFE_RECURSIVE_TARGETS = r"(bin|obj|\.venv|__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache|artifacts|bench[\\/]runs|TestResults)"

ASK: list[tuple[str, str]] = [
    (r"(--mode\s+drive|--drive\b|UPDRAFT_MODE\s*=\s*drive)",
     "This would run Updraft in Drive mode and move the real mouse on this machine. Drive mode belongs in the test VM. Allow only if you are inside the VM."),
    (r"\bbench\b.*\brun\b(?!.*--vm\b)(?!.*--dry-run\b)",
     "This looks like a live benchmark run outside the VM. Live runs should use --vm. Allow only if you are inside the VM."),
    (r"\bwinget\s+install\b|\bchoco\s+install\b|\bscoop\s+install\b", "Installing system software. Confirm before continuing."),
    (r"\bnpm\s+(i|install)\s+-g\b|\bpip\s+install\b(?!.*-e\s)", "Installing packages outside uv. Prefer `uv add --package <member> <pkg>`."),
]


def main() -> None:
    data = read_input()
    command = str((data.get("tool_input") or {}).get("command", ""))
    if not command:
        return

    reason = first_match(DENY, command)
    if reason:
        pre_tool_decision("deny", reason)

    if re.search(r"remove-item\b.*-recurse|(?<!git )\brm\b.*\s-r\b", command, flags=re.IGNORECASE) and not re.search(
        SAFE_RECURSIVE_TARGETS, command, flags=re.IGNORECASE
    ):
        pre_tool_decision("deny", "Recursive delete is allowed only for build outputs (bin, obj, .venv, caches, artifacts).")

    reason = first_match(ASK, command)
    if reason:
        pre_tool_decision("ask", reason)


if __name__ == "__main__":
    main()
