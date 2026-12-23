# ADR 0013: keep the agent within the user's scope

Status: Accepted for stage S1 (the user asked for the proposal to be built). 2026-12-21.

## Context

NVIDIA's NOCA work names five controls enforced outside the model. A code inventory and two review agents found
ways Updraft could act outside the task with no card. See
[the research](../research/2026-12-noca-five-controls.md) and [the proposal](../proposals/scope-controls.md).

## Options

1. Run NOCA or OpenShell: needs WSL2 or Linux plus Docker; breaks the one-click installer.
2. Build the five controls into Updraft in stages.

## Decision

Option 2. S1 tightens the shared gate and the command environment. S2 to S4 (receipts, observation binding, no
replay) follow. S5 (isolation) needs its own ADR.

## Consequences

- New cards: opening a program or script by clicking it, Delete outside a text box, a few more button words,
  cloning or pulling from an unfamiliar place, typing an address the user did not give.
- Commands no longer inherit variables such as `GH_PAT` or `DATABASE_URL`; a tool that needs one will fail.
- ADR 0012 behaviour is otherwise unchanged.
- S3: protocol v1 gains `uia.snapshot.id` and `command.observation`. The host refuses a step whose window or
  control changed since it was looked at, tells the planner why and looks again. No new cards; an approval is used
  once. The holes left are listed in the proposal.

- S4: protocol v1 gains `uia.snapshot.unsure`, and the `dispatch` audit record gains an id and, for a step
  that is not safe to repeat, a fingerprint and description. Repeating a step whose outcome is unknown asks.
  Ordinary repeats do not. The holes left are listed in the proposal.

## Safety and latency

Tightens INV-5, INV-7 and INV-9; loosens nothing. No added model calls, so no added latency. It does not stop
prompt injection: see "Known holes" in the proposal.
