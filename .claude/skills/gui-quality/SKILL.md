---
name: gui-quality
description: Build or change any Updraft UI (command bar, review pill, overlay, tray, settings, onboarding) to the design spec and prove it works across DPI scales, light/dark/high-contrast, long/CJK/RTL text, keyboard and screen readers. Use whenever a widget, window or overlay is added or changed.
---

# GUI quality

The bar is "feels as good as Skydive". That is a feel, so this skill turns it into rules that can be checked.
Read `docs/ui/design-spec.md` first. Skydive's pixel design is not public; do not claim to match it, meet the spec.

## Steps

1. **State the states.** List every state the surface can be in (spec section 2) before writing code. A surface
   without an error, offline and paused design is not finished.
2. **Build with the palette, not colours.** Use `QPalette` roles or the shared tokens. Never write
   `color: #222` or a fixed background on text. Every user-visible string goes through the translation helper;
   the QA harness substitutes long, CJK and RTL text through the `scenario.t(...)` hook in your factory.
3. **Write the factory.** `def build(scenario: Scenario) -> QWidget` in the module, creating a fresh widget with
   every string through `scenario.t(...)`. Add one factory per state that looks different.
4. **Run the matrix** (it runs without a display):

   ```powershell
   uv run python -m updraft_host.ui.qa.matrix run updraft_host.ui.<module>:<factory> --out bench/runs/ui/<name>
   ```

   It exits 1 on any error: contrast, clipping, overflow, target size, missing accessible name, unreachable
   by Tab, no visible focus change, across 4 scales, 3 themes and 4 text sets. Fix the widget, never loosen the
   check. Open `gallery.html` and look at it: the checks cannot judge taste (spacing, hierarchy, alignment).
5. **Test behaviour** with `QTest` and `QSignalSpy` (no extra dependency): Tab order, Esc handling, clicks emit
   the right signal, a countdown reaches zero exactly once, a timeout means cancel.
6. **Overlay or capture-adjacent?** Pick the window class (passive overlay or interactive chrome, see the spec), run
   `check_passive_overlay_flags` or `check_interactive_chrome_flags` in a test, and request the `safety-reviewer`.
   A real-window check (display affinity, no focus steal) is a desktop test with `UPDRAFT_DESKTOP=1`.
7. **Look at it on the real desktop** at least once per change, at two scales, in light and dark. Launch only
   your own window and close it by process id.

## Rules that are not negotiable

- Overlays never take focus or input; the agent cannot see its own UI (INV-11).
- The Stop button is always visible and always works, in every state; nothing runs after a pause or stop (INV-2, INV-3).
- Risky-action review shows a countdown and is never auto-confirmed: a timeout means cancel (INV-5).
- Never display or log field values; passwords and protected surfaces stay hidden (INV-8, INV-9).
- Colour is never the only signal; every control has an accessible name; motion obeys the system setting.
- No new dependency without asking.

## Done means

Matrix exits 0, behaviour tests pass, ruff and mypy are clean, the gallery was inspected, the real window was
looked at, and the PR says which states were checked.
