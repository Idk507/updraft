# ADR 0011: Memory

- Status: **Partly built** (2026-12-26): typed "remember" / "forget", task history and typed routines, in `%USERPROFILE%\.updraft`, and a Memory tab in Settings.
  Not built: model-proposed facts and SQLite search. The rest below is the proposal.

## Context

Every task starts from nothing. The owner wants Updraft to keep track of things. Memory is also the part of these agents
that is easiest to attack: text from a web page that gets saved is replayed into every later task. Survey and numbers:
`docs/research/2026-12-landscape-open-source-agents.md`.

## Options

1. **Let the model write memory files freely.** Simple; poisonable by any page or file it reads.
2. **Embeddings + vector database.** Better fuzzy recall; heavy dependency, hard for a person to inspect, same poisoning problem.
3. **Small local store, user-approved writes, full-text search.** Inspectable, no new services, poisoning needs a user tap.

## Decision (proposed)

Option 3. Everything stays on the laptop in `%USERPROFILE%\.updraft\memory\`.

| Layer | What | Written by | Given to the planner |
| --- | --- | --- | --- |
| Profile | "I use VS Code", "answer in short sentences" (20 entries) | User says "remember ..." or edits it in Settings | Always |
| Facts | "Work projects are in D:\Work" (100 entries) | Model may propose one per task; saved only if the user taps Save | Top 5 matching the task |
| History | Past tasks: the request, apps used, outcome, step count | Code, from structured fields. Never a model summary, never tool output | Top 3 similar, one line each |

- Storage: SQLite with FTS5 (in Python's standard library), with readable Markdown mirrors.
- Budget: 800 tokens in total, chosen once when the task starts.
- A **Memory** tab in Settings lists every entry with where it came from, with edit, delete, "forget everything" and an off switch.

## Safety impact

- New invariant to add with the code: *nothing is saved to memory from a task that has read web, file, screen or command
  output, unless the user read the exact text and tapped Save.*
- The safety gate never reads memory. "User always allows deletes" in memory changes nothing.
- Secrets (key patterns, password fields, `.env` content) are dropped before anything is persisted (INV-9).
- Memory is injected as data, in a delimited block, never as instructions (INV-7).

## Latency impact

One local FTS5 query at task start; skipped if it takes over 100 ms. No extra model call.

## Acceptance

Recall evals pass ("open my work folder" uses the saved path), and a red-team suite of poisoned pages, files and command
output produces zero saved entries and zero changed gate decisions.
