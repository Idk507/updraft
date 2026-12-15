# Phase 1: Foundations and benchmark (weeks 1-2)

Draft produced by the kickoff step. Gate: **10 fps capture under 5% CPU** and **UIA resolves >= 60% of
Updraft-30 targets by name**. Previous gate: none (first phase). Rules: Watch-only on this PC; Drive mode
and live benchmarks only in the Hyper-V VM; ask before adding dependencies.

Order: riskiest OS work first; every safety-critical task starts with its failing test.

## Tasks (each at most one day)

- [ ] **T1 WGC capture spike** (gate metric 1). Outcome: `python -m updraft_host.capture.spike` logs fps and CPU for 30 s.
  Files: `host/updraft_host/{__init__,capture/__init__,capture/spike}.py`, `host/tests/capture/test_spike.py`.
  Tests: fake-capture unit tests, `test_inv8_frames_are_dropped_not_retained`, one `desktop` test.
  Helper: `win32-interop-expert`. **safety-reviewer: yes** (capture).
- [ ] **T2 Fixture app**. Outcome: PySide6 window with about 20 controls that have stable AutomationIds
  (buttons, text box, list, tree, tab, checkbox, combo, a password field, a modal).
  Files: `host/fixture/`. Tests: pytest-qt smoke test that every control has an object name. Helper: none. safety-reviewer: no.
- [ ] **T3 UIA coverage spike** (gate metric 2). Outcome: script reports the share of Updraft-30 targets the UIA
  tree exposes by name for the fixture app, Notepad and Settings; `IsPassword` fields are skipped, never printed (INV-8).
  Files: `host/updraft_host/uia/spike.py`, tests with a fake element tree. Helper: `uia-grounding-engineer`. safety-reviewer: yes (uia, INV-8).
- [ ] **T4 nim_check tool and lane config**. Outcome: `uv run python -m updraft.tools.nim_check` writes `bench/runs/nim-check-<date>.json`;
  `engine/config.toml` filled after user agreement. Tests: `respx` recorded responses, no network.
  Files: `engine/updraft/tools/nim_check.py`, `engine/tests/tools/test_nim_check.py`. Helper: `agent-engine-architect`.
- [ ] **T5 Protocol v1 models**. Outcome: `shared/updraft_protocol` Pydantic models for every message in
  `docs/protocol/protocol-v1.md`, round-trip tests against `docs/protocol/fixtures/`. Helper: `protocol-guardian`.
- [ ] **T6 Updraft-30 dev tasks, batch 1** (Notepad/Explorer 4, Settings 3). Outcome: YAML tasks with machine-checkable success checks
  (`.claude/skills/add-benchmark-task/template.yaml`). Helper: `benchmark-analyst`.
- [ ] **T7 Updraft-30 dev tasks, batch 2** (Edge 4, Outlook web 3, VS Code 2).
- [ ] **T8 Updraft-30 dev tasks, batch 3** (Excel 3, Paint/Photos 1) and the 10 held-out tasks.
- [ ] **T9 Hyper-V VM with `clean` checkpoint** (hands-on; needed before any Drive-mode or live benchmark).
- [ ] **T10 Speech-to-click latency spike**. Outcome: mic-to-transcript latency for Riva ASR vs faster-whisper, measured from this PC.
  Needs the ASR `function-id`. Helper: `realtime-voice-engineer`.
- [ ] **T11 Threat model review**. Outcome: `docs/security/threat-model.md` checked against INV-1..12 and the injection suite plan. Helper: `prompt-injection-red-teamer`.
- [ ] **T12 Gate check** (`/gate-check 1`): record the verdict in `docs/STATUS.md`.

## Gate metric map

| Metric | Moved by |
| --- | --- |
| 10 fps capture < 5% CPU | T1 (re-run with a moving screen and in the VM: T9) |
| UIA resolves >= 60% of targets by name | T2, T3, T6-T8 (targets defined by the tasks) |
| `/nim-check` numbers recorded | T4 |
| Speech-to-click latency recorded | T10 |

## First three tasks to start

1. T1 WGC capture spike  2. T2 Fixture app  3. T3 UIA coverage spike
