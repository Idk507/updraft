"""The path the real pointer takes to a target (ADR 0012, R4): ease-out, so it arrives gently.

Pure arithmetic, no Windows calls, so a test can record the points. The companion cursor on the overlay flies
along the same curve, so what the user sees is what the pointer does.
"""

from __future__ import annotations

GLIDE_MS = 250
GLIDE_STEPS = 12
NEAR_PX = 8  # closer than this: just put it there


def ease_out(t: float) -> float:
    """Cubic ease-out: fast at the start, slow at the end. 0 at t=0, 1 at t=1."""
    return 1 - (1 - t) ** 3


def glide_path(
    start: tuple[int, int], end: tuple[int, int], steps: int = GLIDE_STEPS
) -> list[tuple[int, int]]:
    """The points after ``start`` up to and including ``end``. Empty if the two are already close."""
    if abs(end[0] - start[0]) < NEAR_PX and abs(end[1] - start[1]) < NEAR_PX:
        return []
    points = []
    for i in range(1, steps + 1):
        k = ease_out(i / steps)
        points.append((round(start[0] + (end[0] - start[0]) * k), round(start[1] + (end[1] - start[1]) * k)))
    points[-1] = end
    return points
