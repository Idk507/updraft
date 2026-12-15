---
paths:
  - "bench/**"
---

# Benchmark rules

- Task format: `bench/tasks/<suite>/<id>.yaml` (see `docs/benchmarks/updraft-30.md`). Every task has an
  automatic success check that inspects app state (file contents, UIA values, mailbox via API), never a screenshot guess.
- Live runs only in the Hyper-V VM (`--vm`), restored to the `clean` checkpoint before each task.
- Results go to `bench/runs/<date>-<git-sha>/` as JSONL with the six clocks per action:
  `observe_ms, transport_ms, inference_ms, dispatch_ms, app_ms, verify_ms`.
- Never tune prompts on the held-out split (`bench/tasks/*/heldout/`).
