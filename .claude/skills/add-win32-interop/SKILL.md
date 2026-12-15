---
name: add-win32-interop
description: Add a Win32, COM or WinRT API wrapper to the Python host safely - verified signature, ctypes types, error handling, tests and doc link. Use when host code needs a Windows API that is not yet wrapped.
argument-hint: "[API name, e.g. SetWindowDisplayAffinity]"
allowed-tools: Read, Grep, Glob, Edit, Write, Bash
---

Add Windows API wrapper: **$ARGUMENTS**

1. Search `host/updraft_host/win32/` for an existing wrapper; check whether pywin32, `windows-capture`,
   `uiautomation` or a `winrt-*` package already covers it, and prefer that.
2. Delegate to the `win32-interop-expert` subagent to fetch the official signature, struct layouts,
   flags, return semantics and minimum Windows version from Microsoft Learn.
3. Declare it in `host/updraft_host/win32/<dll>.py` (for example `user32.py`):
   - `_user32 = ctypes.WinDLL("user32", use_last_error=True)`;
   - set `argtypes` and `restype`; structures as `ctypes.Structure` with exact `_fields_`;
   - a doc-URL comment above the declaration.
4. Expose a small typed Python function that raises `OSError(ctypes.get_last_error(), ...)` on failure
   and hides raw handles from callers.
5. Explain to the user in 2-3 sentences what the API does and why Updraft needs it.
6. Tests in `host/tests/win32/`: `ctypes.sizeof` checks for structs, and a behaviour test marked
   `@pytest.mark.desktop` if it needs an interactive session.
7. If the API is on the input, hook, overlay or capture path, add a `@pytest.mark.safety` test and run `safety-reviewer`.

Reference: `reference.md` in this folder lists the APIs Updraft expects to need.
