---
name: gate-check
description: Measure a phase gate - run the test suites and benchmark analysis the gate needs, compare each metric with its target in docs/ROADMAP.md, and record PASS/FAIL in docs/STATUS.md. Use when the user asks whether a phase is done or a gate passes.
argument-hint: "[phase-number | alpha | beta | v1]"
disable-model-invocation: true
allowed-tools: Read, Grep, Glob, Bash, Write, Edit
---

Check the gate for **$ARGUMENTS**.

1. Read the gate's metrics and targets from `docs/ROADMAP.md`.
2. Run what each metric needs (dry-run or recorded runs on the host; live runs only in the VM):
   - unit and safety suites: delegate to the `test-runner` subagent;
   - benchmark metrics: use the newest run in `bench/runs/` for the suite, or ask the user to run
     `pwsh bench/vm/run.ps1 -Suite <suite>` inside the VM; then delegate analysis to `benchmark-analyst`;
   - latency metrics: `/latency-report` on the same run.
3. Build a table: metric, target, measured, source file, PASS/FAIL. Never estimate a number; if a
   metric has no data, mark it `NO DATA` and say how to get it.
4. Update the phase's row in `docs/STATUS.md` with the date (today), git SHA and verdict.
5. If anything fails, list the smallest set of tasks that would make it pass.
