# 0015. Sight (R3): sending a masked screenshot to a vision model

- Status: Proposed (nothing is switched on; the owner decides below)
- Date: 2026-12-21

## Context

Stage R3 of [ADR 0012](0012-revamp-not-rebuild.md) lets the agent look at the screen. Today only UI Automation text
reaches a model, so apps that expose little of it cannot be understood. Screenshots are a new kind of data leaving
the PC: a picture holds everything visible, not only the controls Updraft reads.

**What would leave the PC.** One JPEG per step, at most 1280 pixels on the long side, of the target window, sent by
the engine to the `ground` lane in `engine/config.toml`. With the default NIM provider that is NVIDIA's hosted cloud,
under the provider's retention terms. Only password fields that UI Automation reports would be blacked out. Mail,
chat, documents, names, card numbers, API keys shown as text, a password revealed with "show password" and
notifications drawn inside the window would all be readable.

## Options

1. **Stay text only.** Nothing new leaves the PC. Apps with poor UI Automation stay out of reach.
2. **Masked screenshot, off by default, pixels resolve only to UIA elements.** The model can tell controls apart by
   looking, but cannot click something UI Automation does not list. Keeps CLAUDE.md rule 5.
3. **Option 2 plus clicks at raw coordinates.** Reaches canvas and custom-drawn controls. The gate then judges a click
   on something with no name, so it cannot recognise Send, Delete or Pay (INV-4, INV-5).
4. **A vision model on this PC.** No picture leaves. This laptop is short of memory, so it is unproven here.

## Decision

Not taken. Recommendation: option 2, and ask for option 3 only if the Docker evals show that option 2 is not enough.

The owner must decide:

| # | Question | Recommendation |
|---|---|---|
| S1 | May screenshots be sent to a hosted model at all, and is the setting **off by default**? | A visible setting, off by default, with a sign on the orb while a picture is being sent. |
| S2 | May the host read the **rectangle of password fields**? INV-8 says never read `IsPassword` fields, and today they are skipped entirely (`uia/live.py`). Masking needs `IsPassword` and `BoundingRectangle`, never name or value. | Yes, and reword INV-8 to say exactly that. Without it no screenshot can be sent. |
| S3 | **Raw coordinates** against CLAUDE.md rule 5 ("only near a target an earlier stage found"). ADR 0012 R3 says "act on pixel coordinates". | No for now: a pixel only picks among UIA elements, and no element means refusal. |
| S4 | Which apps may be photographed? INV-8 names never-capture apps, and no such list is applied to capture yet. | Target window only, never the whole desktop; refuse for every app on the input denylist, plus mail, chat and banking until added by the owner. |

## Consequences

**Built** (offline and pure, imported only by `host/tests/safety/test_sight.py`):

- `host/updraft_host/capture/mask.py`: blacks out the given rectangles (with a 2 pixel margin), then downscales and
  JPEG-encodes in memory. No image if the list is unknown (`None`) or anything is not in the expected form.
- `host/updraft_host/capture/sight.py`: maps an image pixel to a screen pixel and to the smallest UIA element
  containing it. Refuses a point with no element, two equally small elements, and a point or a click centre on a mask.

**Not built**, and all needed before it could be switched on:

- Capturing a window (the Phase 1 spike captures a whole monitor and drops every frame).
- Binding a frame to the snapshot it came from, so elements cannot come from another look.
- Noticing that another window covers the target: UIA rectangles ignore it.
- Finding password rectangles. It must be its own walk of the whole window that returns `None` on any error or limit:
  the planning snapshot stops at 150 elements and depth 12 and skips controls it cannot read, so it can miss a field.
- Checking that the window and the password rectangles did not move between reading them and taking the frame
  (read before and after, refuse if different), and binding the frame to a snapshot id.
- The setting, the never-capture list, the protocol message (`/new-protocol-message`), the engine's vision call,
  prompt-injection cases for text in pictures, and the five GUI evals.

## Safety impact

- INV-8: partly covered by tests named `test_inv8_*` (masked before encoding, no image when unknown, masked points
  refused). Limits: an empty list is taken to mean there are no password fields; an app that does not mark its fields
  `IsPassword` is not masked; a rectangle wholly outside the image is ignored, so rectangles and frame must be in the
  same physical pixels.
- INV-9: the frame stays in memory and is left out of `repr`. The host logs must never include it.
- INV-7: text inside a picture is screen data, never an instruction. Sending a picture should mark the task as having
  read untrusted text.
- INV-11: Updraft's overlay windows are already excluded from capture; a live check is needed once capture exists.
- INV-4, INV-5: with option 2 every action still names a UIA element, and a point is refused when a click on
  that element's centre would land on another one.

## Latency / cost impact

ADR 0012 estimates about 1 to 3 s per vision call on NIM. Unknown: measure with the new GUI evals. The offline code
adds one mask, resize and encode per step; not yet measured on a real frame.
