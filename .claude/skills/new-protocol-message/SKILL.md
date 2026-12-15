---
name: new-protocol-message
description: Add or change a protocol v1 message end to end - spec section, shared Pydantic model, fixture, round-trip test, and sender/receiver stubs in host and engine. Use whenever the host and engine need to exchange new data.
argument-hint: "[message.type] [direction host->engine|engine->host] [purpose]"
allowed-tools: Read, Grep, Glob, Edit, Write, Bash
---

Add protocol message: $ARGUMENTS

Keep it one change, in this order:

1. **Spec** - add a section to `docs/protocol/protocol-v1.md`: type, direction, when it is sent, fields
   table (name, type, required, description), example JSON, error cases. Additive only; if the request
   removes or renames a field, stop: that is v2 and needs `/write-adr`.
2. **Fixture** - `docs/protocol/fixtures/<type>.json`, realistic, no secrets (INV-9).
3. **Model** - Pydantic v2 model in `shared/updraft_protocol/messages.py`, added to the discriminated union
   on `type`.
4. **Test** - round-trip test in `shared/tests/test_messages.py` that loads the fixture, validates it,
   dumps it and compares.
5. **Handlers** - sender and receiver stubs in `host/updraft_host/link/` and `engine/updraft/server.py`
   (TODOs are fine if the feature itself is a separate task).
6. Run `uv run pytest shared/tests -q`, then ask the `protocol-guardian` subagent to confirm consistency.
