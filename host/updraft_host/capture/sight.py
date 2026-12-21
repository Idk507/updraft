"""Map a model's image pixel back to the screen and to a UI Automation element (R3 "sight").

OFF: nothing imports this module except its tests (docs/adr/0015-sight.md is Proposed). It does no input.

A model's pixel is a guess, so it is never a target by itself (CLAUDE.md rule 5): it only picks among the
elements UI Automation already found, and where that is unclear the answer is a refusal.
"""

from __future__ import annotations

from collections.abc import Sequence

from updraft_protocol import Element

from updraft_host.capture.mask import MaskedFrame, SightRefused


def to_screen(frame: MaskedFrame, x: int, y: int) -> tuple[int, int]:
    """The screen pixel under the middle of pixel (x, y) of the encoded image."""
    width, height = frame.size
    if not (type(x) is int and type(y) is int and 0 <= x < width and 0 <= y < height):
        raise SightRefused("that point is not a pixel of the image")
    # whole numbers only: (x + 0.5) * source / encoded, rounded down, so it never leaves the window
    return (
        frame.origin[0] + (2 * x + 1) * frame.source_size[0] // (2 * width),
        frame.origin[1] + (2 * y + 1) * frame.source_size[1] // (2 * height),
    )


def element_at(frame: MaskedFrame, x: int, y: int, elements: Sequence[Element]) -> Element:
    """The smallest element containing that pixel. ``elements`` come from the same look as ``frame``."""
    point = to_screen(frame, x, y)
    _refuse_masked(frame, point)
    best = _smallest_at(point, elements)
    left, top, right, bottom = best.bounds
    centre = ((left + right) // 2, (top + bottom) // 2)  # where a click on it would land
    _refuse_masked(frame, centre)
    if _smallest_at(centre, elements) is not best:  # the gate would judge one control and click another
        raise SightRefused("a click there would land on a different control")
    return best


def _smallest_at(point: tuple[int, int], elements: Sequence[Element]) -> Element:
    hits = [e for e in elements if _contains(e.bounds, point)]
    if not hits:
        raise SightRefused("there is no known control at that point")
    smallest = min(_area(e.bounds) for e in hits)
    best = [e for e in hits if _area(e.bounds) == smallest]
    if len(best) != 1:  # the safety gate judges a command by the control's name, so it must not be a guess
        raise SightRefused("two controls fit that point equally well")
    return best[0]


def _refuse_masked(frame: MaskedFrame, point: tuple[int, int]) -> None:
    if any(_contains(rect, point) for rect in frame.masked):  # INV-8
        raise SightRefused("that point is on a password field")


def _contains(rect: tuple[int, int, int, int], point: tuple[int, int]) -> bool:
    return rect[0] <= point[0] < rect[2] and rect[1] <= point[1] < rect[3]


def _area(rect: tuple[int, int, int, int]) -> int:
    left, top, right, bottom = rect
    return (right - left) * (bottom - top)
