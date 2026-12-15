---
name: add-safety-rule
description: Add a deny or confirm rule to the safety gate with tests and a matching red-team case. Use when a new risky action, app or command pattern needs blocking or review.
argument-hint: "[deny|confirm] [what to catch]"
allowed-tools: Read, Grep, Glob, Edit, Write, Bash
---

Add safety rule: $ARGUMENTS

1. Write failing tests first in `engine/tests/safety/test_rules.py`: at least two commands that must be
   caught and two near-misses that must pass. Name them after the invariant (`test_inv5_...`).
2. Add the rule to `engine/updraft/safety/rules.py` with an id (`R-<area>-<n>`), the invariant it
   enforces, a plain-language reason shown to the user, and the action (`deny` or `confirm`).
3. Rules only add restrictions. If the request relaxes an existing rule, stop and ask the user;
   relaxing needs an ADR.
4. If the rule depends on UIA button names (Send, Delete, Buy, Pay, Publish, Post, Transfer), include
   localised names for at least English and Hindi UI, and test both.
5. Ask the `prompt-injection-red-teamer` subagent for 2-3 scenarios that would try to slip past the rule;
   save them in `bench/safety/injection/`.
6. Run `uv run pytest engine/tests/safety -q`, then the `safety-reviewer` subagent.
