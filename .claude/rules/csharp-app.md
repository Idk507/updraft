---
paths:
  - "app/**/*.cs"
  - "app/**/*.csproj"
  - "app/**/*.xaml"
---

# C# app rules

- Target `net8.0-windows10.0.19041.0`; `<Nullable>enable</Nullable>`, `<TreatWarningsAsErrors>true</TreatWarningsAsErrors>`.
- P/Invoke with `[LibraryImport]` (source-generated), `SetLastError = true` where the API sets it, and
  check `Marshal.GetLastPInvokeError()` on failure. Wrap every native handle in a `SafeHandle`.
- Keep interop in `Native/` folders per project (`NativeMethods.User32.cs`, `NativeMethods.Dxgi.cs`);
  public APIs never expose `IntPtr`.
- WinRT (Windows.Graphics.Capture, Windows.Media.Ocr) via CsWinRT projections; dispose
  `Direct3D11CaptureFramePool` and `GraphicsCaptureSession` deterministically.
- UI Automation through FlaUI (UIA3). Cache with `CacheRequest`; never walk the full desktop tree.
- Threads: one STA thread for UIA, one high-priority thread for low-level hooks (no allocations or I/O
  inside the hook callback; hand off through a lock-free queue), UI on the dispatcher.
- DPI: the process is Per-Monitor-V2 aware (app manifest). Convert model pixels to screen points through
  `Updraft.Capture.CoordinateMapper` only.
- No `async void` except event handlers; pass `CancellationToken` through every async path so a pause
  can cancel in-flight work (INV-1, INV-2).
- Logging: `Microsoft.Extensions.Logging` with JSONL sink; never log key material, frames or text from
  password fields (INV-8, INV-9).
- Tests: xUnit + FluentAssertions. Safety tests: `[Trait("Category", "Safety")]` and a name starting with
  the invariant ID, for example `INV2_NoInputAfterPause`.
