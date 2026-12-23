# Updraft design tokens

Logical px. These belong in `host/updraft_host/ui/theme.py`; widgets never hold a literal.

## Type

UI family: Inter, Segoe UI Variable Text, Segoe UI, Microsoft YaHei UI, Yu Gothic UI, Malgun Gothic.
Mono family: Cascadia Mono, Consolas.

| Token | Size / line | Weight | Used for |
|---|---|---|---|
| `type.display` | 22 / 28 | 600 | Onboarding titles |
| `type.title` | 16 / 22 | 600 | Review question, settings window title |
| `type.input` | 15 / 22 | 400 | Command bar field and placeholder |
| `type.body` | 14 / 22 | 400 | Answers, settings row titles, onboarding text |
| `type.label` | 13 / 18 | 500 | Buttons, menu items, section labels |
| `type.meta` | 13 / 18 | 400 | Status, steps, review reason |
| `type.small` | 12 / 16 | 400 | Descriptions, timers (with `tnum`). Never smaller. |
| `type.code` | 13 / 19 | 400 mono | Review command, fenced code |
| `type.code-small` | 12 / 17 | 400 mono | Paths and objects in step rows, inline code |

## Colour

All text pairs below are at least 4.5:1 on the surfaces they are used on. Re-run the gui-quality matrix after any edit.

| Token | Light | Dark | Role |
|---|---|---|---|
| `surface` | `#FFFFFF` | `#212121` | Cards, windows |
| `surface-2` | `#F4F4F4` | `#2F2F2F` | Code blocks, settings cards, hover |
| `surface-3` | `#EAEAEA` | `#3A3A3A` | Pressed |
| `border` | `#E5E5E5` | `#383838` | Card outline, inset dividers (decorative) |
| `border-strong` | `#8A8A8A` | `#767676` | Outline of a control that has no fill (3:1 non-text) |
| `text` | `#0D0D0D` | `#ECECEC` | Primary text and icons |
| `text-2` | `#5D5D5D` | `#ABABAB` | Secondary text, placeholder |
| `ink` | `#0D0D0D` | `#ECECEC` | Fill of the primary button |
| `ink-hover` | `#2E2E2E` | `#FFFFFF` | |
| `on-ink` | `#FFFFFF` | `#0D0D0D` | Text on `ink` |
| `danger` | `#B42318` | `#FF7A70` | Destructive confirm fill, error text and glyph |
| `danger-hover` | `#912018` | `#FF968E` | |
| `on-danger` | `#FFFFFF` | `#0D0D0D` | Text on `danger` |
| `ring` | `#2563EB` | `#7AB0FF` | Keyboard focus ring, 2 px, 2 px offset |
| `busy` | `#2563EB` | `#7AB0FF` | Running spinner and dot |
| `wait` | `#8A5A00` | `#F0B44C` | Waiting for the user, countdown |
| `ok` | `#0F7A55` | `#3ECF8E` | Done |

High contrast: ignore this table and map to `QPalette` roles, as `theme._from_palette` does today.

## Spacing

4 px grid: `space.1` 4, `space.2` 8, `space.3` 12, `space.4` 16, `space.5` 20, `space.6` 24, `space.8` 32.

| Place | Value |
|---|---|
| Card padding, command bar | 8 vertical, 16 horizontal on the input row |
| Card padding, review card | 20 |
| Window padding, settings and onboarding | 24 |
| Gap between related rows | 8 |
| Gap between sections | 24 |
| Gap between buttons (body to body) | 8 |
| Gap between stacked floating cards | 8 |

## Radii

| Token | px | Used for |
|---|---|---|
| `radius.bar` | 26 | Command bar card (half its 52 px idle height) |
| `radius.card` | 20 | Review card, settings cards, onboarding window content |
| `radius.menu` | 12 | Menus, popovers |
| `radius.block` | 10 | Code blocks, inputs inside settings |
| `radius.item` | 8 | Menu items, step row hover |
| `radius.full` | h / 2 | Buttons |

## Control sizes

| Control | Size |
|---|---|
| Button height | 36 (32 minimum), horizontal padding 16 |
| Icon button | 36 circle, 18 px icon, 1.75 px stroke, round caps |
| Settings row | 48 minimum |
| Menu item | 32 |
| Step row | 28 |
| Status dot | 8, inside a 20 px icon column |

## Elevation

Painted shadows: two layers, black, no colour tint. Dark theme also keeps the 1 px `border`.

| Token | Layer 1 (y, blur, alpha) | Layer 2 (y, blur, alpha) light | Dark alphas | Used for |
|---|---|---|---|---|
| `shadow.none` | - | - | - | Anything inside a card, high contrast |
| `shadow.float` | 1, 3, 0.06 | 8, 24, 0.12 | 0.24 / 0.40 | Command bar |
| `shadow.modal` | 2, 6, 0.08 | 12, 32, 0.18 | 0.30 / 0.50 | Review card |
| `shadow.menu` | 1, 2, 0.06 | 4, 16, 0.12 | 0.24 / 0.36 | Tray menu |

## Motion

All durations become 0 when Windows "Animation effects" is off.

| Token | Duration | Easing | Used for |
|---|---|---|---|
| `motion.hover` | 100 ms | `QEasingCurve.OutQuad` | Fill changes |
| `motion.press` | 60 ms | `OutQuad` | Pressed state |
| `motion.enter` | 180 ms | `OutCubic` | New content fading in, 4 px upward translate |
| `motion.exit` | 120 ms | `InQuad` | Content fading out |
| `motion.state` | 160 ms | `OutCubic` | Status change, Send appearing |
| `motion.spinner` | 900 ms per turn | `Linear` | Current step only; static arc under reduced motion |

Exceptions: Stop's availability, a review card's buttons and anything on the pause path are never animated or delayed.
