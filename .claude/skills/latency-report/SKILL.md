---
name: latency-report
description: Summarise latency from a benchmark or session log - speech-to-first-action, event-to-reaction, and the six clocks per action - and say which stage dominates. Use when the user asks how fast Updraft is or why it is slow.
argument-hint: "[run folder or log file]"
allowed-tools: Read, Grep, Glob, Bash
---

Latency report for: $ARGUMENTS (default: newest folder in `bench/runs/`).

1. Run `uv run python bench/tools/latency.py <path> --json` to compute numbers;
   if the script is missing, write it first (read JSONL, group by lane and action type, median/p90 per clock).
2. Report:
   - speech-to-first-action median / p90 vs target 1.5 s;
   - screen-event-to-reaction median / p90 vs target 700 ms (UIA-observable events);
   - per-clock medians (`observe, transport, inference, dispatch, app, verify`) and the share of total;
   - model calls per task and how many speculative actions were committed vs discarded.
3. Name the dominant clock and the top two changes most likely to cut it, referring to the gap analysis
   (batching, speculation, trigger gate, UIA-first grounding, cheaper decision model, self-hosted NIM instead of the hosted endpoint).
4. Never estimate a number; if a field is missing from the logs, say so.
