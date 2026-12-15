---
paths:
  - "docs/protocol/**"
  - "shared/**"
  - "host/updraft_host/link/**"
  - "engine/updraft/server.py"
---

# Protocol v1 rules

- `docs/protocol/protocol-v1.md` is the source of truth; `shared/updraft_protocol/messages.py` is its only
  code implementation, imported by both host and engine. Never define message models elsewhere.
- Every message uses the envelope `{type, id, ts, data}`; `type` is dotted lowercase (`action.result`).
- Additive changes only within v1 (new optional fields, new message types). Removing or renaming a field
  needs v2 and an ADR.
- Field names are `snake_case`. Use a Pydantic discriminated union on `type`.
- Each message has a fixture in `docs/protocol/fixtures/<type>.json` and a round-trip test in `shared/tests/`.
- Frames travel as binary WebSocket messages preceded by a JSON `frame` metadata message with the same `id`.
- Never put secrets, password-field text or unmasked never-capture pixels in a message (INV-8, INV-9).
