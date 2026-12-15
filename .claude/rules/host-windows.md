---
paths:
  - "host/**/*.py"
  - "host/pyproject.toml"
---

# Windows host rules (Python)

- Windows APIs only through typed wrappers in `host/updraft_host/win32/`: declare each ctypes function once
  with `argtypes`/`restype`, load DLLs with `ctypes.WinDLL("user32", use_last_error=True)`, raise
  `OSError(ctypes.get_last_error(), ...)` on failure. Prefer pywin32 where it already wraps the API.
  Put the Microsoft Learn URL in a comment above each declaration.
- Structs: `ctypes.Structure` with `_fields_` matching the docs exactly; add a test asserting
  `ctypes.sizeof(...)` for 64-bit Windows.
- DPI: the host calls `SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)` before
  creating any window. Convert model pixels to screen points only through `capture/coords.py`.
- Threads: Qt UI on the main thread; capture on its own thread; UIA on one STA thread
  (`comtypes.CoInitialize()` / `uiautomation.UIAutomationInitializerInThread`); never block the Qt thread.
  Cross-thread calls to Qt go through signals.
- Input: every `SendInput` call goes through `input/executor.py`, which checks the `Local\UpdraftPause`
  named event (`WaitForSingleObject(handle, 0)`) immediately before each event and tags `dwExtraInfo`
  with `AGENT_TAG` (INV-1, INV-2).
- Guard process (`guard/`): message loop plus LL hooks only. Hook callbacks do no I/O, no logging and no
  allocation-heavy work; they set the event, post to a queue and return `CallNextHookEx` quickly.
- Overlay (PySide6): `Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool | Qt.WindowTransparentForInput`,
  `WA_TranslucentBackground`, `WA_ShowWithoutActivating`, then `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` (INV-11).
- UIA: skip elements whose `IsPassword` is true and never log their values (INV-8).
- Windows-only dependencies use the marker `; sys_platform == 'win32'` so lint and unit tests still run elsewhere.
- Tests: pytest. Tests needing a real desktop are marked `@pytest.mark.desktop`; safety tests are marked
  `@pytest.mark.safety` and named `test_inv<N>_...`.
