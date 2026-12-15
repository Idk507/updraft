# Gap analysis (condensed)

Full version: "Gap analysis" tab of the proposal doc. Each gap names the research that closes it and the
component that implements it.

| Gap | Fix | Component | Source | Release |
| --- | --- | --- | --- | --- |
| S1 Model call per step | Batched actions with UIA preconditions; R0 speculation; reflect on failure only | planner, speculator | UFO2 speculative multi-action (up to 51% fewer LLM calls); Speculative Actions (ICLR 2026); OSWorld-Human (planning/reflection 75-94% of latency) | Alpha |
| S2 No cheap watching | Trigger gate: UIA events + dirty rects + compiled watch conditions | Capture, Uia, session | StreamBridge; Em-Garde | Beta |
| S3 GUI-only actions | Router: MCP -> API/COM -> sandboxed script -> UIA -> pixels | router | CoAct-1 (OSWorld 60.8%, WAA 52.5%); UFO2 hybrid GUI-API; Windows agent connectors | Alpha/Beta |
| A1 Grounding in pro apps | Coarse-to-fine zoom, specialist model, confidence, overlay disambiguation | grounding | ScreenSpot-Pro; ScreenSeekeR; FastFocus; POINTS-GUI-G; GUI-Actor; GroundCascade | Alpha/Beta |
| A2 Long-task variance | Plan best-of-N live; behaviour best-of-N in delegate mode | planner, decide | Agent S3 bBoN (OSWorld 62.6 -> 69.9%) | Beta/v1.0 |
| A3 Looping | Loop detector, subgoal budgets | session | OSWorld-Human (66% of steps wasted looping in long failures) | Alpha |
| L1 No memory | Skill store: distil, retrieve, replay | skills | Agent Workflow Memory; CUA-Skill; SKILL.md mining | Beta |
| L2 Can't learn from user | Show-me-once recording | Control, skills | Demonstration-based agents | v1.0 |
| L3 Shallow personalisation | Per-app learned preferences | session | - | Beta |
| P1 Prompt injection | Planner/reader split, taint tracking, Windows injection suite | safety, planner | CaMeL; RedTeamCUA (ASR up to 50%); OS-Harm | Alpha/Beta |
| P2 Whole screen leaves PC | On-device redaction; local mode | Capture, grounding | Fara-7B (on-device CUA) | Alpha/v1.0 |
| P3 Shared mouse | Agent desktop venue | App, Control | UFO2 PiP desktop; Windows Agent Workspace | v1.0 |
| E1 Windows platform unused | MCP client for agent connectors | router, mcp | Windows agentic platform | Alpha |
| E2 No co-use benchmark | Updraft-Live | bench | - (new) | Beta |
| E3 No on-device Windows model | Fine-tune small model on opt-in data | models | Fara-7B approach | After v1.0 |
