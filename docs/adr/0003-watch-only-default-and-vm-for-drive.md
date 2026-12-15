# 0003. Watch-only by default; Drive mode and live benchmarks only in a VM during development

- Status: Accepted
- Date: 2026-12-15

## Context

A development build that drives the real mouse can damage the developer's machine or send real
messages. Claude Code itself may start the app or benchmarks while working.

## Options

1. **Watch-only default; Drive mode and live benchmarks gated to a Hyper-V VM; hooks ask before Drive on the host.**
2. Allow Drive mode on the host with a confirmation dialog.

## Decision

Option 1. `.claude/hooks/guard_shell.py` asks before commands containing `--mode drive` or live
`bench ... run` without `--vm`.

## Consequences

Slightly slower local iteration; much lower risk. The VM checkpoint also makes benchmark runs reproducible.

## Safety impact

Protects the developer during development; product invariants unchanged.

## Latency / cost impact

None at runtime.
