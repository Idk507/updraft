# Updraft UI design spec (draft)

Status: draft from the overnight session of 2026-12-15. Needs the owner's review before it becomes binding.
Source of Skydive facts: `overnight/research/skydive-ui.md` (OpenAI launch post and Help Center). Anything
marked **[choice]** is an Updraft decision, not something Skydive is known to do. Skydive's pixel-level
design (sizes, motion, type, blur, orb states) is **not publicly documented**; where this spec gives numbers,
they are our own and are tested, not copied.

## 1. What the user sees

| Surface | Spec | Basis |
|---|---|---|
| Command bar | Small floating panel, top centre of the active monitor. Drag to either top corner and it stays there. Hotkey toggles it (default `Ctrl+Space`, changeable). Hover shows an X to minimise. | Skydive: verified |
| Voice / typing | Mic and keyboard are one toggle (`Ctrl+D`). No push-to-talk. A waveform shows the mic is live; clicking it closes the mic. | Skydive: verified |
| Companion cursor | A coloured orb that is the agent's pointer. It glides to targets, never teleports (**[choice]**: 120-240 ms ease-out, none under reduced motion). | Skydive: orb verified; motion **[choice]** |
| Annotations | Text, circles, arrows and drawings on a click-through overlay. The user can change their colours. Remove by asking, or hover and click the X at the upper-left corner. | Skydive: verified |
| Review pill | Before a risky action (send a message, delete files) the agent pauses. Updraft shows a visible countdown with Confirm and Cancel, never auto-confirmed (INV-5). | Skydive pauses "a few seconds"; the visible countdown is ours |
| Stop | A Stop button in the command bar, `Esc` twice within 1 s, or the hotkey. Moving the mouse takes control back. **[choice]** Updraft guarantees nothing continues after this: INV-2, INV-3. | Skydive: methods verified, but it admits "some actions may continue" |
| Tray | Tray icon with state colour. Skydive has no menu-bar item (Dock and sidebar only), so this is our addition for Windows. | **[choice]** |
| Settings | Shortcut, custom instructions, Action speed (Deliberate / Balanced default / Fast), Model speed, overlay colours, cursor speed. | Skydive: verified, plus PRD R11 |
| Onboarding | Permissions one at a time, each explained: capture, then accessibility, then optional microphone, then shortcut. Windows has no Screen Recording prompt, so the first step is explaining what is captured. | Skydive order verified; Windows adaptation **[choice]** |

## 2. States (every surface must be designed for all of them)

`idle`, `listening`, `thinking`, `planning (streaming)`, `acting`, `awaiting review`, `paused (by user)`,
`paused (guard)`, `done`, `error`, `offline (engine down)`, `rate-limited`.
Each state needs: a label (never colour alone), an icon shape that differs from the other states, and a
screen-reader announcement. Errors say what happened and what to do next, with no jargon or codes shown by
default.

## 3. Visual rules

- Fonts: Segoe UI Variable (system) for UI, no custom font. Body 14 px, secondary 12 px minimum, never below 12.
- Spacing on a 4 px grid. Pointer targets >= 32 px comfortable, never below 24 px (WCAG 2.2 2.5.8).
- Colours come from the active palette only; no hard-coded text colours in widgets (the QA harness catches
  these). Text contrast >= 4.5:1 (7:1 in high contrast). Colour is never the only signal.
- Both light and dark follow the Windows setting live; high-contrast mode follows system colours.
- Corners 8 px on panels, 6 px on controls. One accent colour, user-changeable for overlays.
- Panel material: solid-colour fallback always; translucency (Mica / acrylic) is optional and must still pass
  contrast on the solid fallback.
- Motion: only transform and opacity, 120-240 ms ease-out, nothing loops except the listening waveform.
  Respect the Windows "animation effects" setting: no motion at all when it is off.

## 4. Behaviour rules

- Never steal focus. Two window classes, each with its own automated flag check:
  1. **Passive overlay** (highlights, circles, companion cursor): frameless, topmost, tool window, non-activating,
     translucent, **click-through**, no focus (`check_passive_overlay_flags`).
  2. **Interactive chrome** (command bar, review pill): frameless, topmost, tool window, non-activating, but it
     **accepts clicks**. Click-through chrome would make Stop and Confirm unusable (`check_interactive_chrome_flags`).
  Both are excluded from capture with `SetWindowDisplayAffinity(WDA_EXCLUDEFROMCAPTURE)` (INV-11), so the agent
  never sees its own UI. The flag checks cover the Qt side; capture exclusion is a real-window desktop test.
  Implementation: `host/updraft_host/overlay`. Every overlay or chrome window must go through
  `attach(widget, WindowClass.PASSIVE | INTERACTIVE)` and show through `guard.show()`. `attach` applies the Qt flags,
  the Win32 styles and `WDA_EXCLUDEFROMCAPTURE`, reads them all back, and raises `OverlayError` (so nothing is shown)
  if anything did not stick. The guard re-checks when Qt re-creates the native window and hides the widget if it
  cannot repair it. Proof: `python -m updraft_host.overlay.selftest --capture` shows a magenta excluded window and a
  cyan normal one, captures with WGC, and requires cyan seen, magenta absent, and magenta visible again when the
  exclusion is switched off (negative control). Needs Windows 10 build 19041 or later.
  The command bar and review pill are not attached by hand: `host/updraft_host/shell.py` (`OverlayShell`) builds both
  through `attach`, owns the Activity state (idle, running, awaiting review, paused) and decides when the user may type
  (only while the agent cannot act; revoked in the same call that lets it act again). Rules it enforces: no session
  starts unless the bar with its Stop button is verified, visible and unable to take focus; minimise is ignored while
  the agent can act; a Stop click signals the pause event before anything else; a review that cannot be shown safely
  is cancelled, never confirmed. `host/updraft_host/input/gate.py` (`DispatchGate`) is what the input executor calls
  before every event: it refuses while paused or while the guard's event is missing, while any overlay can take
  focus, for keys when an Updraft window is in the foreground, and for clicks that would land on a clickable
  Updraft window (so the agent cannot press its own Confirm). Proof on real windows:
  `python -m updraft_host.overlay.selftest --shell`.
- The in-widget Esc-twice handler is a fallback only. The hard stop is the guard process's global hook (INV-3).
- The review pill carries the id of the pending action in its signals, ignores Confirm for 300 ms after it
  appears, gives Cancel the initial focus, and treats a timeout as cancel (INV-5).
- Never cover what the user is looking at: the bar is small and movable; annotations are click-through.
- **[choice]** `Esc` must not clear a typed draft. (Skydive's `Esc` can clear a draft when the text field has focus.)
  `Esc` x2 stops the agent; one `Esc` only closes menus.
- Multi-monitor: the bar opens on the monitor with the pointer; the overlay covers one monitor per window.
- DPI: every layout must work at 100, 125, 150 and 200 percent, and when moved between monitors of different DPI.
- Text expands: German-style long labels, CJK and right-to-left must not clip or overflow (layout is mirrored for RTL).
- Keyboard: every control reachable by Tab in a sensible order, every shortcut documented in the UI, a visible
  focus ring on every control.
- Screen readers: every control has an accessible name; state changes are announced (live region).
- Usage and mic: show a usage warning at 10-40 percent that fades itself, and ask before continuing at 50 percent.
  Show that the mic is open at all times it is open. **[choice]**: auto-close the mic after 60 s of silence.

## 5. Acceptance (what "done" means for any UI change)

1. `uv run python -m updraft_host.ui.qa.matrix run <module>:<factory> --out bench/runs/ui` exits 0:
   no errors across 4 scales x 3 themes x 4 text sets.
2. A human has looked at the gallery (`gallery.html`) and at the live window on the real desktop.
3. Every state in section 2 has a screenshot in the gallery.
4. `safety-reviewer` has passed any overlay or capture-adjacent change.
