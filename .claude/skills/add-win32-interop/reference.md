# Windows APIs Updraft expects to use (from Python)

| Area | API | Where | How from Python |
| --- | --- | --- | --- |
| Capture | Windows.Graphics.Capture, DXGI Desktop Duplication (dirty rects) | host/capture | `windows-capture` (`WindowsCapture`, `DxgiDuplicationSession`) |
| Capture exclusion | `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE = 0x11)` | host/overlay | ctypes user32; Windows 10 2004+; INV-11 |
| Displays | `EnumDisplayMonitors`, `GetMonitorInfoW`, `GetDpiForMonitor`, `SetProcessDpiAwarenessContext` | host/capture | ctypes user32 / shcore |
| Input | `SendInput` (`MOUSEINPUT`, `KEYBDINPUT`, `KEYEVENTF_UNICODE`, `MOUSEEVENTF_VIRTUALDESK`) | host/input | ctypes user32; tag `dwExtraInfo` |
| Keys | `VkKeyScanExW`, `GetKeyboardLayout`, `MapVirtualKeyExW` | host/input | ctypes user32 |
| Hooks | `SetWindowsHookExW(WH_MOUSE_LL=14 / WH_KEYBOARD_LL=13)`, `CallNextHookEx`, `GetMessageW` | host/guard | ctypes, guard process only |
| Hotkeys | `RegisterHotKey`, `UnregisterHotKey` | host/guard | ctypes user32; default Ctrl+Alt+Space |
| Pause event | `CreateEventW`, `SetEvent`, `ResetEvent`, `WaitForSingleObject` on `Local\UpdraftPause` | host/guard, host/input | pywin32 `win32event` |
| Windows | `SetForegroundWindow`, `AllowSetForegroundWindow`, `SetWindowPos`, `EnumWindows`, `GetWindowThreadProcessId` | host/input | pywin32 `win32gui`, `win32process` |
| Overlay | Qt flags `FramelessWindowHint`, `WindowStaysOnTopHint`, `Tool`, `WindowTransparentForInput` | host/overlay | PySide6 |
| UIA | `IUIAutomation`, patterns, events, `IsPassword` | host/uia | `uiautomation`, `comtypes` (STA thread) |
| OCR | `Windows.Media.Ocr.OcrEngine` | host/capture | `winrt-Windows.Media.Ocr` |
| Audio | WASAPI capture | host/audio | `sounddevice` |
| Secrets | Windows Credential Manager | host/ui | `keyring` (WinVaultKeyring backend) |
