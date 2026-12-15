# 0004. Python only, in three processes (guard, host, engine)

- Status: Accepted
- Supersedes: 0001
- Date: 2026-12-15

## Context

ADR 0001 split the product into a C# Windows app and a Python engine. The sole developer is strong in
Python and does not know C#. Python can reach every Windows API Updraft needs: `windows-capture`
(Windows.Graphics.Capture and DXGI duplication), `uiautomation`/`comtypes` (UI Automation), ctypes
(`SendInput`, low-level hooks, `SetWindowDisplayAffinity`), pywin32 (named events, windows), PySide6
(tray, bar, overlay), `sounddevice` (WASAPI), `keyring` (Credential Manager).

The real risk of Python is the GIL: a busy process can delay a low-level hook callback, which would
threaten INV-1 (pause within 100 ms), and Windows silently removes hooks that time out.

## Options

1. **All Python, three processes:** guard (hooks, hotkeys, pause event), host (Windows work, UI), engine (models).
2. All Python, two processes (hooks inside the host). Simpler, but the pause path shares the GIL with capture and Qt.
3. Keep C# for the host (ADR 0001). Best native performance; the developer must learn C# first.

## Decision

Option 1. The guard process does nothing but pump messages and run hook callbacks; it signals pauses
through the manual-reset named event `Local\UpdraftPause`, which the host's executor checks before every
input event. Protocol models live once in `shared/updraft_protocol`, removing the dual C#/Python definitions.

## Consequences

One language, one toolchain (uv), one test runner. Packaging uses a Python bundler (for example
PyInstaller or Nuitka) instead of MSIX-native builds. If the Phase 2 gate shows capture or overlay
performance is insufficient in Python, replace only that component with a native module (Rust via
PyO3, or C#) behind the same interface, recorded in a new ADR.

## Safety impact

INV-1, INV-2 and INV-12 are enforced by the guard process and the executor's event check, independent of
host load. Test: `test_inv1_pause_under_host_load` in `host/tests/safety/` runs the pause path while the
host is saturated with capture work.

## Latency / cost impact

Python overhead is small next to model latency (hundreds of ms). Capture through `windows-capture` is
native Rust code. Measure in Phase 1: 10 fps capture under 5% CPU; pause under 100 ms under load.
