---
name: ui-design
description: Visual design system and PySide6 technique for making Updraft's UI look polished (ChatGPT-desktop style) - fonts, type scale, colours, spacing, elevation, motion, and specs for the command bar, step timeline, review card, answer view, settings, onboarding and tray. Use when designing, redesigning, restyling or reviewing how any Updraft surface looks, or when someone says the UI looks bad, cheap or unfinished. Pair it with gui-quality, which covers proving the UI works.
---

# Updraft UI design

This skill decides **how it looks**. `.claude/skills/gui-quality/SKILL.md` decides **how it is proved** (QA matrix,
DPI, contrast, keyboard, screen readers). Use both; do not repeat its checks here. Exact values live in
[references/tokens.md](references/tokens.md): read it before writing any size, colour or duration.

Start from `docs/design/ui-redesign-brief.md` for what is wrong today and the order of work.
`docs/ui/design-spec.md` is older; where it disagrees on font or radii, the brief lists the conflict for the owner.
Safety rules in the spec and in `docs/safety-invariants.md` always win over this skill.

## The look in one paragraph

A quiet, near-monochrome tool in the family of the ChatGPT desktop app. White or charcoal surfaces, one ink
colour, soft large radii, one real shadow, generous air, and text that is excellent. Colour appears only when it
means something: blue for focus and work in progress, amber for waiting on the user, red for failure or a
destructive confirm. At any moment exactly one element is the loudest. If you are unsure, remove a border, remove
a colour, and add 4 px of space.

## Rules that decide most arguments

1. **One primary action per state.** Idle: Send. Running: Stop. Review: the user's decision. Everything else is quiet.
2. **Three text sizes per surface, at most**, and two weights (400 and 500; 600 only for titles).
3. **Separate with space first, then with a fill, last with a line.** Never a border around a fill around a border.
4. **Radii nest**: inner radius = outer radius minus the padding between them.
5. **Alignment is a grid**: every left edge of text in a surface sits on the same x. Icons sit in a 20 px column.
6. **Machine text is mono.** Commands, paths, URLs, file names, key combos. Human text is Inter.
7. **Never truncate what the user must act on**: an error's next step, a command under review, an answer.
8. **Sentence case, short verbs.** "Stop", "Run command", "Test key". No "Something went wrong" without a next step.

## Font

- **UI: Inter 4.x** (SIL OFL 1.1). Bundle static TTFs Regular, Medium, SemiBold in
  `host/updraft_host/ui/assets/fonts/` together with its `OFL.txt`, and include them in the packaged build.
  Do not rename or subset without reading the OFL's reserved-name clause. Get the files from the official
  rsms/inter release; downloading them needs the owner's yes.
- **Mono: Cascadia Mono** (ships with Windows 11, OFL), fallback Consolas. Nothing to bundle.
- **Fallback chain for UI**: `Inter`, `Segoe UI Variable Text`, `Segoe UI`, `Microsoft YaHei UI`, `Yu Gothic UI`,
  `Malgun Gothic`. The app must look acceptable if the font files are missing.
- Why not Geist: also OFL and good, but tighter and more "developer"; Inter is closer to the reference look and
  holds up better at 12-14 px. Why not OpenAI Sans or SF Pro: not licensed for us.
- Why not stay on Segoe UI Variable: the current UI already resolves to it, and it is the look the owner rejected.

## Components

All sizes are logical px. States required for every surface are in design-spec section 2.

### Command bar

- One card, 600 wide (min 520), radius 26, `surface`, `shadow.float`. The text field has **no fill and no border**:
  the card is the field. Focus is shown by the card's border turning `ring`, and by the caret.
- Row, 52 high: 16 padding, input (15 px), then 36 px circular controls with 6 gap: Mic, then the primary slot.
- **Stop is always visible and enabled (INV-3).** Change its emphasis, never its presence: idle = quiet outline
  circle with the stop glyph; running or awaiting review = solid `ink` pill, glyph plus the word "Stop". Send is a
  separate solid circle with an up-arrow that appears when there is text and the user may type. Reserve Stop's
  width so it does not move under the pointer between states. It never fades, animates in, or sits in a menu.
- Minimise appears on hover or keyboard focus of the card (it must stay reachable by Tab).
- Idle shows no status row: "Ready" is noise. The status row (dot + word + detail, 13 px) appears for other states.

### Running: step timeline

- Grows below the input row inside the same card, divided by 12 px of space, not a rule.
- One row per step, 28 high: 20 px icon column (spinner arc for current, check for done, cross for failed, hollow
  circle for skipped), then a verb phrase in 13 px, then the object in mono 12 px `text-2`.
- Current step in `text`, earlier steps in `text-2`. Show the last 4; older ones collapse to "6 earlier steps",
  which expands. Max height 240, then scroll. Elapsed time right-aligned in tabular figures.
- Only the current step animates.

### Review / confirm card

- Separate card under the bar, 8 px gap, width 480 to 600, radius 20, padding 20.
- Order, top to bottom: title as a question ("Run this command?", "Delete this file?"); **the real command block**;
  the reason in 13 px `text-2`; countdown line; buttons.
- **INV-5: the command block shows the exact text the host built with `rules.describe`.** `Qt.PlainText`, mono 13 px,
  on `surface-2`, radius 10, padding 12, selectable, wraps at any character, never elided, never re-worded, never
  rendered as markdown, never replaced by a friendly paraphrase. Over 8 lines it scrolls and shows a visible
  "N more lines" label. The model's own description may not appear as the headline.
- Buttons right-aligned, 36 high: Cancel (quiet, initial focus) then the confirm, labelled with the verb ("Run",
  "Delete", "Send"). Confirm is `danger` for destructive actions, `ink` otherwise. Keep the 300 ms arm delay.
- Countdown: "Cancels in 12 s" plus a 2 px depleting line, tabular figures. It reads as a safe timeout, so it
  must never look like a progress bar that leads to the action happening.

### Answer view (markdown)

- Same card, below the steps. 14 px on 22 px line height, paragraph gap 10, max height 420 then scroll, Copy button.
- Support: paragraphs, bold, italic, lists, inline code, fenced code (mono on `surface-2`, radius 10), simple tables.
- Agent output is untrusted (INV-7). Render with `QTextDocument.setMarkdown` using `MarkdownNoHTML`, block every
  resource load (`loadResource` returns nothing, so no images or remote fetches), and do not auto-open links. A link
  shows its real destination. Moving a label from `PlainText` to markdown needs tests and the `safety-reviewer`.
- Style through `QTextDocument.setDefaultStyleSheet` plus block formats; Qt supports only a small CSS subset.

### Settings

- 560 x auto. Sections as cards on `surface-2`: 13 px label above the card, rows inside at 48 high with title left
  (14 px), control right, description under the title (12 px `text-2`), rows split by inset 1 px `border`.
- Choice between two modes = two selectable cards with title, one-line description and a check, not bare radios.
- Secondary buttons hug their text. Footer: Cancel and Save, right-aligned, 16 gap from content.

### Onboarding

- Not the settings dialog. 520 x 600, one idea per screen, 3 to 4 screens: what Updraft does; paste and test the key;
  choose "Only suggest" or "Do things for me"; learn the hotkey and how to stop it.
- Each screen: 48 px mark, 22 px title, one or two sentences of 14 px, one primary button at a fixed position,
  Back as a text button, step dots. A failed key test is shown inline with what to do next.

### Tray menu and icon

- Menu: radius 12, padding 6, items 32 high with radius 8 hover fill, 13 px, 16 px icons, separator before Quit,
  hotkey hint right-aligned on "Show Updraft". First row is a disabled status line ("Ready", "Working").
- Icon: draw at 16, 20, 24, 32 and 48 px separately (scaling a 64 px drawing blurs). State is a corner badge with a
  distinct shape as well as a colour. Provide light-taskbar and dark-taskbar variants.
- A `QMenu` is its own top-level window: it must still pass the process window audit (INV-11).

## PySide6 technique

- **Load fonts once, before any widget exists**: `QFontDatabase.addApplicationFont(path)` per file, check the id is
  not -1, read the family from `applicationFontFamilies(id)` (never hard-code what Windows will call it). Resolve
  files through the same path logic the packaged app uses.
- **Build fonts in one function** in `theme.py`: `setFamilies(chain)`, `setPixelSize`, `setWeight`. Set the app font
  too, so menus, tooltips and message boxes match. Tabular figures: `font.setFeature(QFont.Tag("tnum"), 1)` (Qt 6.7+).
- **Hinting**: start with `PreferVerticalHinting` for Inter and compare against `PreferFullHinting` at 100 percent on
  a real screen; 125/150 percent will look fine either way. Never use faux bold or a weight that is not loaded.
- **Line height**: `QLabel` has none. For multi-line prose use `QTextDocument` with
  `QTextBlockFormat.setLineHeight(..., ProportionalHeight)`; keep single-line labels as labels.
- **Stylesheets for Qt-drawn widgets, `paintEvent` for chrome.** Every value comes from `theme`. No hex in widgets.
- **High contrast** replaces all tokens with palette roles and drops shadows and translucency. Keep that path.
- **Shadows on frameless windows**: give the window a transparent margin (24 px) and paint a cached, pre-blurred
  9-slice shadow into it in `paintEvent`. Do not put `QGraphicsDropShadowEffect` on a card: it rasterises all the
  children, softens text and repaints slowly. The margin changes the window rect, so re-check placement, hit
  testing, `OverlayShell.stop_problems` and the dispatch gate, run `overlay.selftest --shell` and `--capture` when a
  human allows a desktop run, and request the `safety-reviewer`.
- **Mica / acrylic**: `DwmSetWindowAttribute` with `DWMWA_SYSTEMBACKDROP_TYPE` = 38 (Windows 11 22H2+; 2 = Mica,
  3 = acrylic). Limits: it does not show through a layered window (what Qt makes for `WA_TranslucentBackground`), it
  goes solid when the window is inactive (our chrome is non-activating, so nearly always), and it is off under
  battery saver or "Transparency effects: off". **Decision: opaque bar and review card. Mica is an optional extra
  for Settings and onboarding only.** For their title bars set `DWMWA_USE_IMMERSIVE_DARK_MODE` = 20.
- **High DPI**: think in logical px and let Qt 6 scale; keep the default PassThrough rounding. Draw icons as vectors
  or per-DPR pixmaps (`setDevicePixelRatio`). Hairlines: offset by half a device pixel. Re-render caches on
  `QEvent.DevicePixelRatioChange`.
- **Motion**: `QVariantAnimation` driving `update()` or opacity. Do not animate top-level geometry on every frame of a
  translucent window; resize once and fade the new content in. Zero duration when Windows animations are off
  (`SPI_GETCLIENTAREAANIMATION`). Nothing may delay Stop or the appearance of a review card's buttons.

## Screenshot-and-critique loop

Do not call UI work done from reading code. For every change:

1. **Render before.** A throwaway script in the session scratchpad: `QT_QPA_PLATFORM=offscreen`, load Inter, Segoe UI
   and Cascadia Mono with `addApplicationFont` (offscreen has no fonts), stub `keys.current` and `preferences.load` so
   nothing real is read, build each widget in each state, `widget.grab()`, compose one contact sheet per theme on a
   mid-grey background. No real app, no real windows, no desktop input.
2. **Use hostile content**: a 300-character PowerShell command, a two-sentence error, a markdown answer with a list and
   code, 7 steps, a German label. Short demo strings hide every problem.
3. **Look at the PNG** with Read. Write down the five worst things in order, each as "what I see -> what token or rule
   fixes it". Run the checklist below against it.
4. **Fix the top three, render again, compare side by side.** At least two rounds; stop when the checklist is clean.
5. **Then** run the gui-quality matrix and behaviour tests, and ask for a human look on the real desktop (offscreen
   rendering does not show ClearType, DWM shadows or real hinting; say so in the report).

## "Looks cheap" checklist

Any hit is a defect.

- [ ] Raw markdown visible: `**`, backticks, `#`
- [ ] A command or path in a proportional font, or broken as `C:` / newline / `\Users`
- [ ] An error or instruction cut off with `...`
- [ ] A permanently black or red button while nothing is happening
- [ ] A pill inside a pill, or a bordered box inside a bordered box
- [ ] Body text in semibold, or a whole paragraph in bold
- [ ] More than three font sizes on one surface, or 16 px bold as the only hierarchy
- [ ] Padding that differs left vs right or top vs bottom without a reason
- [ ] Text closer than 12 px to a rounded edge
- [ ] Buttons stretched to fill width for no reason
- [ ] Default Fusion or Win32 radios, scrollbars, menus or tooltips next to custom controls
- [ ] A floating window with no shadow, over a white app
- [ ] Icons of different stroke widths, or mixed glyph and emoji icons
- [ ] Digits that jiggle while a timer counts
- [ ] Layout jumping when text streams in, or a button moving under the pointer
- [ ] Focus ring shown after a mouse click, or clipped by its parent
- [ ] Gradients, glows, coloured shadows, or more than one accent colour
- [ ] Checked only in one theme, or only with short English text

## Alternative: playful "Block" skin

The owner once floated a Minecraft-ish feel. Do it only if they pick it, and as a second token set, not a fork:
radii 6, a hard 3 px bottom shadow instead of blur, grass-green running accent, 8-bit-style icons, a pixel display
face (Pixelify Sans, OFL) for titles and the wordmark only. Body text, commands and the review card stay in Inter
and Cascadia Mono. Never use Mojang's font, textures, logo or name.
