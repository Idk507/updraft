"""Black out password fields in a frame, then downscale and JPEG-encode it, all in memory (R3 "sight").

OFF: nothing imports this module except its tests (docs/adr/0015-sight.md is Proposed). It captures nothing,
sends nothing, and never writes an image to a file or a log.

INV-8: the order is fixed, mask first and encode second, and anything unclear gives no image at all.
All coordinates are physical screen pixels (the host is per-monitor DPI aware, so a display scale of 150%
only means more pixels). A rectangle is (left, top, right, bottom) with right and bottom outside it.

This masks only the rectangles it is given. It cannot tell whether that list is complete.
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field

import numpy as np
import numpy.typing as npt
from PIL import Image

Rect = tuple[int, int, int, int]

MASK_MARGIN = 2  # pixels added round each password field, for its border and for rounding
MAX_SIDE = 1280
QUALITY = 80


class SightRefused(RuntimeError):
    """No image, or no target. The text never contains anything read from the screen (INV-7)."""


@dataclass(frozen=True)
class MaskedFrame:
    """A masked, encoded frame and what is needed to map its pixels back to the screen."""

    jpeg: bytes = field(repr=False)  # kept out of repr so it cannot slip into a log
    size: tuple[int, int]  # width and height of the encoded image
    source_size: tuple[int, int]  # width and height before downscaling
    origin: tuple[int, int]  # screen position of the top left pixel; negative left of or above the primary
    masked: tuple[Rect, ...] = field(repr=False)  # what was blacked out, in screen coordinates


def _is_ints(value: object, length: int) -> bool:
    # ``type(...) is int`` on purpose: a bool or a float here means the caller has something else
    return type(value) is tuple and len(value) == length and all(type(v) is int for v in value)


def _rgb_copy(image: object) -> npt.NDArray[np.uint8]:
    """Our own RGB pixels: the caller's image is not changed and none of its metadata is carried over."""
    if isinstance(image, Image.Image):
        if "A" in image.getbands() or "transparency" in image.info:  # converting would reveal hidden pixels
            raise SightRefused("the image has transparency")
        pixels = np.array(image.convert("RGB"), dtype=np.uint8)
    elif isinstance(image, np.ndarray) and image.dtype == np.uint8:
        pixels = np.array(image, dtype=np.uint8)
    else:
        raise SightRefused("the image is not a PIL image or an 8-bit array")
    if pixels.ndim != 3 or pixels.shape[2] != 3 or pixels.size == 0:
        raise SightRefused("the image is not a non-empty RGB picture")
    return pixels


def encode_masked(
    image: object,
    origin: tuple[int, int],
    password_rects: list[Rect] | tuple[Rect, ...] | None,
    *,
    max_side: int = MAX_SIDE,
    quality: int = QUALITY,
) -> MaskedFrame:
    """``image`` (RGB) with every password field black, no side longer than ``max_side``, as a JPEG.

    ``password_rects`` is in screen coordinates. ``None`` means "not known" and is refused; an empty list
    means "looked, and there are none"."""
    if password_rects is None:
        raise SightRefused("it is not known where the password fields are")
    if not isinstance(password_rects, list | tuple):
        raise SightRefused("the password fields are not a list of rectangles")
    rects = tuple(password_rects)  # one copy: what is checked is exactly what is masked
    if not _is_ints(origin, 2):
        raise SightRefused("the window position is not known")
    if not (max_side >= 1 and 1 <= quality <= 95):
        raise SightRefused("the encoding settings are out of range")
    for rect in rects:
        if not (_is_ints(rect, 4) and rect[0] < rect[2] and rect[1] < rect[3]):
            raise SightRefused("a password field has no usable rectangle")

    pixels = _rgb_copy(image)
    height, width = pixels.shape[:2]
    ox, oy = origin
    masked: list[Rect] = []
    for left, top, right, bottom in rects:
        if right <= ox or left >= ox + width or bottom <= oy or top >= oy + height:
            # a field of this window that misses its picture means the position or scale is wrong
            raise SightRefused("a password field lies outside the picture")
        left, top = left - MASK_MARGIN, top - MASK_MARGIN
        right, bottom = right + MASK_MARGIN, bottom + MASK_MARGIN
        # clipped at 0 on every edge: a negative slice index would count from the other side
        pixels[max(top - oy, 0) : max(bottom - oy, 0), max(left - ox, 0) : max(right - ox, 0)] = 0
        masked.append((left, top, right, bottom))

    picture = Image.fromarray(pixels)
    scale = min(1.0, max_side / max(width, height))
    size = (max(1, round(width * scale)), max(1, round(height * scale)))
    if size != (width, height):
        picture = picture.resize(size, Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    picture.save(buffer, format="JPEG", quality=quality)
    return MaskedFrame(buffer.getvalue(), size, (width, height), origin, tuple(masked))
