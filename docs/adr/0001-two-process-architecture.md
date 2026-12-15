# 0001. Two processes: C# Windows app and Python agent engine

- Status: Superseded by 0004
- Date: 2026-12-15

## Context

Updraft needs low-latency, reliable access to Windows APIs (WGC, DXGI, UIA, SendInput, LL hooks,
layered windows) and fast iteration on prompts, model adapters and agent logic.

## Options

1. **C# app + Python engine over a local WebSocket.** Best Windows API access; fastest model-side iteration; one seam to test.
2. Single Rust + Tauri codebase. One language, cross-platform later; slower prompt/agent iteration, thinner UIA tooling.
3. All Python (ctypes/comtypes). Fastest start; weakest overlay, hooks and capture performance.

## Decision

Option 1. The pause path and all OS work stay in C#; all model work stays in Python; protocol v1 is the only seam.

## Consequences

Two toolchains and a protocol to keep in sync (mitigated by `/new-protocol-message`, shared fixtures and
`protocol-guardian`). The engine can later serve other clients (Linux, macOS) unchanged.

## Safety impact

INV-1/2/12 enforced in the app without waiting on the engine. Engine crash -> app pauses.

## Latency / cost impact

Localhost WebSocket adds ~1 ms per message; frames as binary avoid base64 overhead.
