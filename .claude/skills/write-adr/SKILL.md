---
name: write-adr
description: Record an architecture decision as an ADR in docs/adr using the project template - context, options, decision, consequences, safety and latency impact. Use when a design choice is made or changed.
argument-hint: "[short decision title]"
allowed-tools: Read, Glob, Write
---

Write an ADR for: $ARGUMENTS

1. Find the next number in `docs/adr/` (`NNNN-kebab-title.md`).
2. Copy the structure of `docs/adr/template.md`. Fill every section; list at least two real options.
3. Include "Safety impact" (which invariants, if any) and "Latency/cost impact" with expected numbers
   or "unknown - measure with <bench task>".
4. If it supersedes an ADR, set the old one's status to `Superseded by NNNN` and link both ways.
5. Status starts as `Proposed`; the user changes it to `Accepted`.
