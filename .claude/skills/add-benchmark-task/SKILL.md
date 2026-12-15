---
name: add-benchmark-task
description: Add a task to the Updraft-30 or Updraft-Live benchmark with setup, natural-language request, automatic success check and human reference trajectory. Use when the user wants a new evaluation task.
argument-hint: "[suite: updraft30|live|grounding] [app] [task idea]"
allowed-tools: Read, Grep, Glob, Write, Edit
---

Add benchmark task: $ARGUMENTS

1. Read `docs/benchmarks/updraft-30.md` for the format and `bench/tasks/` to avoid duplicates.
2. Write `bench/tasks/<suite>/<app>-<short-name>.yaml` using `template.yaml` in this folder.
3. The success check must inspect real state (file content hash, UIA property, API query, registry
   value), never a screenshot judgement.
4. Write a human reference trajectory (minimal steps) so efficiency can be scored like OSWorld-Human.
5. For `live` tasks add the timed events: scripted speech (path to a WAV fixture), interruptions
   (mouse move at t=..., correction utterance at t=...), and the expected reaction.
6. Mark irreversible steps (`irreversible: true`) so the harness checks a review pause appeared.
