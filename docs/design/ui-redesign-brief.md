# UI redesign brief

Basis: the command bar, review pill and settings dialog rendered offscreen (Qt 6, Fusion, Segoe fonts, light and dark,
2026-12-16) plus the code. Not judged on a real screen: ClearType, DWM effects, the native tray menu.
How to build it: `.claude/skills/ui-design/SKILL.md`.

## Critique, worst first

1. **The review card makes the dangerous thing hard to read.** A shell command is drawn in proportional 16 px semibold
   in a 340 px card and wraps as `Remove-Item -Path C:` / `\Users\sam\...` / `-Recurse -Force`. Title text, command and
   "Why I am asking" are one label with one style, so the exact command INV-5 exists to show does not stand out. There is
   no code block, no scroll for long commands, and a destructive Confirm looks identical to Save.
   `ui/review_pill.py:98-104`, `__main__.py:390-396`.
2. **Answers show raw markdown.** `**3 invoices**` and backticked file names appear literally, in a plain `QLabel` with
   no line height, no scroll, no copy, and a silent cut at 700 characters. This is the product's main output.
   `ui/command_bar.py:248-256`, `ui/command_bar.py:273-282`.
3. **Progress and errors are one elided 12 px line.** While working, the user sees `Running: Get-ChildItem ... *.p...`
   and no history of steps. On failure the fix is what gets cut: `Check your internet connecti...`. The app feels like
   it is doing nothing, then like it broke. `ui/command_bar.py:137-163`, `ui/command_bar.py:235-241`.
4. **The type is flat and default.** Segoe UI Variable Text at 12, 12, 13, 13, 14, 15 and 16 px with semibold as the
   only hierarchy, no line height, no mono anywhere, no tabular figures for the countdown. It reads as a Windows utility
   dialog. This is most of "the fonts are so bad". `ui/theme.py:163-168` and every `theme.font(...)` call.
5. **The bar has no focal point and no depth.** A grey pill inside a white pill, three controls, and a status line
   squeezed against the bottom edge. The loudest element is a solid black Stop even when idle and nothing can be
   stopped, and there is no Send button at all. No shadow, so over a white app it looks like a sticker.
   `ui/command_bar.py:200-247`, `ui/style.py:21-31`, `ui/theme.py:171-181`.
6. **Settings looks like a form from 2012.** Stock radio buttons beside custom pills, uneven gaps between a radio and
   its description, no grouping, no identity. It is also the first-run screen, so it is the first impression, and there
   is no onboarding. `ui/settings.py:74-150`, `ui/settings.py:180`, `__main__.py:651`.
7. **The tray is unfinished.** An unstyled three-item `QMenu`, and one static icon scaled down from 64 px that never
   shows state, though the spec asks for state colour. `tray.py:12-28`, `tray.py:43-47`.
8. **Nothing moves.** State changes and the answer appearing are hard cuts, and the window jumps in height through
   `adjustSize()`. `ui/command_bar.py:282`, `ui/command_bar.py:297-307`.

What is already good and must survive: the token module, live light/dark and high-contrast switching, per-state dot
shapes, accessible names, reserved space so Stop does not move, and every INV-3/5/11 mechanism in `shell.py`.

## Decisions for the owner

- **Bundle Inter (OFL 1.1, about 1 MB for three weights).** `docs/ui/design-spec.md:33` says "no custom font";
  approving this changes that line. Without approval, stages 1-5 still work on the Segoe fallback but will look less new.
- **Radii.** `docs/ui/design-spec.md:38` says 8/6 px; the code already uses 28/24/19 and the reference look is large
  radii. Proposal: adopt the skill's 26/20/10 and update the spec.
- **Direction.** Default is the monochrome ChatGPT-desktop look. The blocky playful skin is possible later as a second
  token set; it is not in these stages.

## Staged plan

Each stage is one PR, ships on its own, and ends with before/after PNGs in light and dark plus a green gui-quality
matrix for the factories it touched.

### Stage 1: tokens, type and font loading
Scope: `ui/theme.py`, `ui/style.py`, font assets, packaging. New tokens applied to existing layouts; no layout changes.
- Inter loads in dev and in the packaged build; with the files deleted the app still starts on the fallback chain.
- No pixel size, colour or radius literal for text styles outside `theme.py`.
- Menus and tooltips use the same family. High-contrast output is unchanged.

### Stage 2: review card
Scope: `ui/review_pill.py`, plus passing command and reason to it as separate fields.
- A 300-character command is fully readable (mono, scroll), character-for-character equal to the host-built text.
- Question title, command block, reason and countdown are four visually distinct levels.
- Destructive confirms use `danger` and a verb label. Cancel focus, arm delay, timeout-cancels tests pass unmodified.
- `safety-reviewer` returns PASS.

### Stage 3: command bar and step timeline
Scope: `ui/command_bar.py`, the calls into it from `__main__.py`.
- Idle shows input, Mic and Send/Stop with no status row; running shows the current step plus up to 3 earlier ones.
- A two-sentence error is shown in full.
- Stop is visible and enabled in all nine `BarState` values (parametrised test) and does not move between states.
- `OverlayShell` tests pass unmodified.

### Stage 4: answer view
Scope: the answer area of the command bar.
- Bold, lists, inline code and fenced code render; a 3,000-character answer scrolls and can be copied in full.
- Tests: raw HTML is inert, an image URL causes no resource load, a link does not open by itself.
- `safety-reviewer` returns PASS (this relaxes a `PlainText` rule on untrusted text).

### Stage 5: elevation and motion
Scope: painted shadow margin on bar and review card, enter/exit and state transitions.
- Both cards show `shadow.float` / `shadow.modal`; high contrast shows none.
- With Windows animation effects off, every duration is 0. Stop and review buttons are never delayed.
- `overlay.selftest --shell` and `--capture` pass on a real desktop (needs a human-approved run); `safety-reviewer` PASS,
  because the margin changes the window rect that `OverlayShell.stop_problems` reads.

### Stage 6: settings, onboarding, tray
Scope: `ui/settings.py`, new `ui/onboarding.py`, `tray.py`.
- First run opens a 3-4 screen onboarding instead of Settings; it can be completed with the keyboard alone.
- Settings uses section cards and selectable mode cards; no stock radio is visible.
- Tray icon is crisp at 16-48 px and shows idle, working, waiting and error by shape and colour; the menu matches the
  app and passes the process window audit.

Order matters only for stage 1 first and stage 5 after 2 and 3. If only two can be done, do 1 and 2 + 3.
