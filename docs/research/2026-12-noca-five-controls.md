# NOCA and the five scope controls (read 2026-12-21)

## Sources

Read by research agents; nothing from either project was installed or run.

- https://research.nvidia.com/ai-security/five-controls-help-keep-computer-use-agents-within-scope (dated 2026-12-18)
- https://docs.nvidia.com/noca/docs/overview, `quickstart/requirements`, `quickstart/installation`, `architecture` (partly
  as a model summary), `how-it-works/controllers`, `docs/inference`
- https://github.com/NVIDIA/NOCA (README), https://github.com/NVIDIA/OpenShell (README and `WINDOWS.md` on the
  `windows` branch)

Not read: the NOCA white paper (the PDF did not come through), arXiv 2612.29645, the per-controller guides.

## NOCA in short

A computer-use framework: a CLI, an agent runtime in an OpenShell sandbox, and three HTTPS controllers on the target
machine (computer 8000, browser 8001, terminal 8002, bearer tokens). Apache-2.0, described as experimental.

- The operator host is Linux, macOS on Apple Silicon, or Windows through WSL2, with Docker.
- Windows amd64 is a published **target** controller. It needs a logged-in, unlocked desktop.
- No Python library was found. Its NIM setup is the one Updraft uses (`integrate.api.nvidia.com`, `NVIDIA_API_KEY`).
- OpenShell's native Windows path says it is not a production-qualified security boundary.

**Verdict: take the design, not the code.** Running NOCA would need WSL2 and Docker on the user's laptop, would not
work for a one-click installer, and would replace Updraft's host, which already has Stop, the pause event and the
input gate. This can be revisited if its Windows computer controller proves better than Updraft's grounding.

## The five controls

All five are enforced outside the model.

| Control | Threat | What the article does |
| --- | --- | --- |
| 1. Separation of authority | A misled agent reaches beyond its task | Credentials never enter the sandbox; tool calls and approvals are signed and bound to exact arguments; egress is an allowlist |
| 2. Observation-bound actions | The screen changes between looking and acting | Every observation has an id and version; every action carries them; the controller checks them and focus, geometry and occlusion, else refuses |
| 3. Reconciliation instead of replay | A retry repeats an effect | Record each step before dispatch; after an interruption mark it uncertain, look at the target or ask; never replay |
| 4. Exact-call approvals | What runs differs from what was approved | Approval is bound to the call, its arguments and the observation; a changed target voids it; single use |
| 5. Evidence-gated completion | The model claims success without proof | Success needs each requirement to cite a recorded observation and no action unresolved |

The article reports task success rates (for example 88.1% full success on OSWorld 1.0 with Claude Opus 5.5) but no
containment or attack-success figures; it calls that work ongoing. Its evidence check confirms that a citation exists,
not that it is relevant.
