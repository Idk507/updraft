---
paths:
  - "host/updraft_host/guard/**"
  - "host/updraft_host/input/**"
  - "host/updraft_host/overlay/**"
  - "host/updraft_host/capture/**"
  - "engine/updraft/safety/**"
  - "engine/updraft/speculator/**"
  - "engine/updraft/router/**"
---

# Safety-critical code rules

You are editing code that enforces `docs/safety-invariants.md`. Extra rules apply:

1. Write or update the failing test first, named after the invariant (`test_inv1_...`, `test_inv7_...`).
2. The pause path lives in the guard process and the executor's event check; it must not await the
   engine, a model, the network or disk.
3. Never add a code path that sends input or performs a UIA action without checking `Local\UpdraftPause`
   immediately before it.
4. Rules are additive: you may add deny or confirm rules freely; relaxing one needs the user's approval and an ADR.
5. Speculation: only reversibility class R0. If unsure of a class, treat it as R2 (irreversible).
6. Script execution (router): constrained PowerShell runspace or Python with an allowlist, preview shown,
   confirm for any write or delete.
7. Before finishing, run the `safety-reviewer` subagent on the diff and address every finding.
