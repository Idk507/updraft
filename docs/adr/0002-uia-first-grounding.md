# 0002. UI Automation first, vision second

- Status: Accepted
- Date: 2026-12-15

## Context

Public models have no native video stream; each vision call costs latency and money, and single-pass
vision grounding fails on dense high-resolution apps (ScreenSpot-Pro).

## Options

1. **Grounding chain MCP/API -> UIA -> OCR -> zoom search -> vision model -> confidence check.**
2. Vision-only grounding (Skydive-style, model sees pixels and returns coordinates).

## Decision

Option 1. Raw coordinates are accepted only near something an earlier stage found.

## Consequences

Background mode works without moving the pointer; fewer vision calls; custom-drawn apps still need the
vision stages. Requires UIA caching on an STA thread.

## Safety impact

`IsPassword` elements skipped (INV-8). UIA names enable rule matching on Send/Delete/Buy buttons (INV-5).

## Latency / cost impact

UIA match < 30 ms vs 500+ ms for a vision call. Measure coverage in Phase 1 (gate: >= 60% of targets).
