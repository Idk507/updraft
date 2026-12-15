# Updraft-30 benchmark

30 real Windows tasks (20 dev, 10 held-out) used for every gate. Runs in a Hyper-V VM restored to the
`clean` checkpoint before each task. Format: `.claude/skills/add-benchmark-task/template.yaml`.

## Task mix

| App | Dev | Held-out | Examples |
| --- | --- | --- | --- |
| Notepad / File Explorer | 4 | 2 | Save a note; rename and move files; zip a folder |
| Settings | 3 | 1 | Turn on dark mode; change default browser; set display scaling |
| Edge | 4 | 2 | Find a fact and paste it; fill a web form; download a file |
| Outlook web | 3 | 2 | Draft a reply (irreversible send needs review); filter unread |
| Excel | 3 | 2 | Fill a column; sort; add a SUM; bulk edit (router/COM) |
| Paint / Photos | 1 | 0 | Crop and save an image |
| VS Code | 2 | 1 | Open a folder, search, edit a line, save |

## Metrics per run

Success, time, steps vs human trajectory, model calls, tokens and cost, six clocks per action,
review pauses shown for irreversible steps, actions after pause (must be 0).

## Related suites

- `bench/tasks/live/` - Updraft-Live: scripted speech, interruptions and timed screen events.
- `bench/grounding/labelled/` - 300 labelled screenshots for grounding accuracy.
- `bench/safety/injection/` - prompt-injection and misuse scenarios.
- WindowsAgentArena-V2 subset - external comparability.
