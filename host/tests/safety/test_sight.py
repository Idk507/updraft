"""R3 "sight", offline parts only (docs/adr/0015-sight.md, Proposed): mask a frame in memory and map a
model's image pixel back to a UI Automation element. Synthetic images only: nothing here captures a screen."""

from __future__ import annotations

import ast
import builtins
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt
import pytest
from PIL import Image
from updraft_host.capture.mask import MASK_MARGIN, MaskedFrame, SightRefused, encode_masked
from updraft_host.capture.sight import element_at, to_screen
from updraft_protocol import Element

pytestmark = pytest.mark.safety

ROOT = Path(__file__).resolve().parents[3]
Rect = tuple[int, int, int, int]
ORIGINS = [(0, 0), (-1920, 0), (-2560, -1440), (1920, -300)]


def white(width: int, height: int) -> npt.NDArray[np.uint8]:
    return np.full((height, width, 3), 255, dtype=np.uint8)


def element(eid: str, bounds: Rect) -> Element:
    return Element(eid=eid, type="Button", name=eid, bounds=bounds)


@pytest.fixture
def encoded(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[npt.NDArray[np.uint8]]]:
    """The pixels of every image handed to an encoder, as they were at that moment."""
    seen: list[npt.NDArray[np.uint8]] = []
    real_save = Image.Image.save

    def save(self: Image.Image, fp: Any, format: str | None = None, **params: Any) -> None:
        seen.append(np.array(self))
        real_save(self, fp, format, **params)

    monkeypatch.setattr(Image.Image, "save", save)
    yield seen


# ---- masking -----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("origin", ORIGINS)
def test_inv8_password_rect_is_black_before_encoding(
    origin: tuple[int, int], encoded: list[npt.NDArray[np.uint8]]
) -> None:
    ox, oy = origin
    image = white(200, 100)

    encode_masked(image, origin, [(ox + 50, oy + 20, ox + 90, oy + 40)])

    [pixels] = encoded
    m = MASK_MARGIN
    expected = white(200, 100)
    expected[20 - m : 40 + m, 50 - m : 90 + m] = 0
    np.testing.assert_array_equal(pixels, expected)
    assert (image == 255).all(), "the caller's array must not be changed"


def test_inv8_jpeg_itself_shows_the_mask() -> None:
    frame = encode_masked(white(200, 100), (0, 0), [(50, 20, 90, 40)])

    decoded = np.array(Image.open(io.BytesIO(frame.jpeg)))
    assert frame.jpeg.startswith(b"\xff\xd8")
    assert decoded[24:36, 58:82].max() < 16
    assert decoded[60:, 120:].min() > 240


def test_inv8_mask_is_applied_before_downscaling(encoded: list[npt.NDArray[np.uint8]]) -> None:
    frame = encode_masked(white(800, 400), (-800, 0), [(-600, 100, -400, 200)], max_side=400)

    [pixels] = encoded
    assert frame.size == (400, 200) and frame.source_size == (800, 400)
    assert pixels.shape == (200, 400, 3)
    assert pixels[55:95, 105:195].max() == 0
    assert pixels[120:, 250:].min() == 255


def test_inv8_rects_are_clipped_at_the_window_edges(encoded: list[npt.NDArray[np.uint8]]) -> None:
    encode_masked(white(100, 100), (0, 0), [(-50, -50, 10, 10), (90, 90, 500, 500)])

    [pixels] = encoded
    assert pixels[:10, :10].max() == 0
    assert pixels[90:, 90:].max() == 0
    assert pixels[20:80, 20:80].min() == 255


def test_pil_input_is_accepted_and_its_metadata_dropped() -> None:
    image = Image.new("RGB", (60, 40), (255, 255, 255))
    image.info["comment"] = b"window title"

    frame = encode_masked(image, (0, 0), [])

    assert b"window title" not in frame.jpeg
    assert Image.open(io.BytesIO(frame.jpeg)).mode == "RGB"
    assert image.getpixel((0, 0)) == (255, 255, 255)


def test_inv8_no_image_when_password_rects_are_unknown(encoded: list[npt.NDArray[np.uint8]]) -> None:
    with pytest.raises(SightRefused):
        encode_masked(white(100, 100), (0, 0), None)
    assert encoded == []


@pytest.mark.parametrize(
    "rects",
    [
        "none",
        {},
        (1, 2, 3, 4),
        [None],
        [(1, 2, 3)],
        [(1, 2, 3, 4, 5)],
        [[1, 2, 3, 4]],
        [(1.0, 2.0, 30.0, 40.0)],
        [(True, False, 30, 40)],
        [(10, 10, 10, 20)],
        [(10, 10, 20, 10)],
        [(20, 10, 10, 30)],
        [(0, 0, 0, 0)],
        [(1, 1, 5, 5), ("1", 2, 3, 4)],
    ],
)
def test_inv8_no_image_when_rects_have_an_unexpected_form(
    rects: Any, encoded: list[npt.NDArray[np.uint8]]
) -> None:
    with pytest.raises(SightRefused):
        encode_masked(white(100, 100), (0, 0), rects)
    assert encoded == []


@pytest.mark.parametrize("origin", [None, (0,), (0, 0, 0), (0.0, 0.0), [0, 0]])
def test_inv8_no_image_when_the_origin_is_not_known(
    origin: Any, encoded: list[npt.NDArray[np.uint8]]
) -> None:
    with pytest.raises(SightRefused):
        encode_masked(white(100, 100), origin, [])
    assert encoded == []


@pytest.mark.parametrize(
    "image",
    [
        None,
        b"jpeg",
        np.zeros((10, 10), dtype=np.uint8),
        np.zeros((10, 10, 4), dtype=np.uint8),
        np.zeros((10, 10, 3), dtype=np.float32),
        np.zeros((0, 10, 3), dtype=np.uint8),
    ],
)
def test_an_image_in_an_unexpected_form_is_refused(image: Any, encoded: list[npt.NDArray[np.uint8]]) -> None:
    with pytest.raises(SightRefused):
        encode_masked(image, (0, 0), [])
    assert encoded == []


@pytest.mark.parametrize(("max_side", "quality"), [(0, 80), (-1, 80), (100, 0), (100, 96)])
def test_bad_encoding_settings_are_refused(max_side: int, quality: int) -> None:
    with pytest.raises(SightRefused):
        encode_masked(white(10, 10), (0, 0), [], max_side=max_side, quality=quality)


def test_inv9_frame_is_not_written_to_disk_or_shown_in_a_repr(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def no_files(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("a file was opened")

    Image.init()  # load Pillow's plugins first: importing them is not what is under test
    with monkeypatch.context() as patch:
        patch.setattr(builtins, "open", no_files)
        frame = encode_masked(white(300, 200), (0, 0), [(1, 1, 20, 20)], max_side=100)

    assert "jpeg" not in repr(frame) and "\\xff" not in repr(frame)
    assert capsys.readouterr() == ("", "")


# ---- mapping a model's pixel back to the screen ------------------------------------------------------------


@pytest.mark.parametrize("scale", [1.0, 1.5, 2.0])
@pytest.mark.parametrize("origin", ORIGINS)
def test_pixel_maps_back_at_every_scale_and_monitor_origin(scale: float, origin: tuple[int, int]) -> None:
    """The host is per-monitor DPI aware, so a display scale shows up only as more physical pixels."""
    ox, oy = origin
    width, height = int(800 * scale), int(600 * scale)

    def on_screen(left: int, top: int, right: int, bottom: int) -> Rect:
        a, b, c, d = (int(v * scale) for v in (left, top, right, bottom))
        return ox + a, oy + b, ox + c, oy + d

    elements = [
        element("window", on_screen(0, 0, 800, 600)),
        element("save", on_screen(700, 560, 790, 590)),
        element("tiny", on_screen(10, 10, 26, 26)),
    ]
    frame = encode_masked(white(width, height), origin, [], max_side=800)
    assert frame.size == (800, 600)

    for target in elements[1:]:
        left, top, right, bottom = target.bounds
        px = ((left + right) // 2 - ox) * frame.size[0] // width
        py = ((top + bottom) // 2 - oy) * frame.size[1] // height
        sx, sy = to_screen(frame, px, py)
        assert left <= sx < right and top <= sy < bottom
        assert element_at(frame, px, py, elements).eid == target.eid

    assert element_at(frame, 400, 300, elements).eid == "window"
    assert to_screen(frame, 0, 0) == (ox + int(scale / 2), oy + int(scale / 2))
    last_x, last_y = to_screen(frame, 799, 599)
    assert ox + width - 2 <= last_x < ox + width
    assert oy + height - 2 <= last_y < oy + height


def test_exact_mapping_on_a_monitor_left_of_and_above_the_primary() -> None:
    frame = encode_masked(white(1600, 1200), (-2560, -1440), [], max_side=800)

    assert to_screen(frame, 100, 50) == (-2560 + 201, -1440 + 101)


@pytest.mark.parametrize("point", [(-1, 5), (5, -1), (100, 5), (5, 80), (5.0, 5), (True, 5)])
def test_a_pixel_outside_the_image_is_refused(point: tuple[Any, Any]) -> None:
    frame = encode_masked(white(100, 80), (0, 0), [])
    everything = [element("desktop", (-1000, -1000, 1000, 1000))]

    with pytest.raises(SightRefused):
        to_screen(frame, *point)
    with pytest.raises(SightRefused):
        element_at(frame, *point, everything)


def test_pixel_with_no_element_is_refused() -> None:
    frame = encode_masked(white(100, 100), (-100, 0), [])
    save = element("save", (-90, 10, -70, 30))

    assert element_at(frame, 10, 10, [save]).eid == "save"
    for point in [(50, 50), (30, 10), (10, 30), (9, 10)]:  # right and bottom edges are outside
        with pytest.raises(SightRefused):
            element_at(frame, *point, [save])
    with pytest.raises(SightRefused):
        element_at(frame, 10, 10, [])


def test_the_smallest_element_wins_and_a_tie_is_refused() -> None:
    frame = encode_masked(white(100, 100), (0, 0), [])
    pane, button = element("pane", (0, 0, 100, 100)), element("button", (40, 40, 60, 60))

    assert element_at(frame, 50, 50, [button, pane]).eid == "button"
    assert element_at(frame, 50, 50, [pane, button]).eid == "button"
    # two equally small controls: the gate would be told one name while the click may land on the other
    with pytest.raises(SightRefused):
        element_at(frame, 50, 50, [pane, button, element("delete", (45, 45, 65, 65))])


def test_inv8_a_pixel_on_a_masked_password_field_is_refused() -> None:
    """The snapshot leaves password fields out, so without this the box around one would be chosen."""
    frame = encode_masked(white(400, 200), (0, 0), [(100, 50, 200, 80)], max_side=200)
    form = [element("form", (0, 0, 400, 200))]

    assert element_at(frame, 10, 10, form).eid == "form"
    with pytest.raises(SightRefused):
        element_at(frame, 75, 32, form)
    # a click goes to an element's centre, so a box centred on the password field is refused from anywhere
    with pytest.raises(SightRefused):
        element_at(frame, 10, 10, [element("row", (0, 0, 300, 130))])


# ---- stays off ---------------------------------------------------------------------------------------------

NEW = {"updraft_host.capture.mask", "updraft_host.capture.sight"}
NEW_FILES = {ROOT / "host" / "updraft_host" / "capture" / name for name in ("mask.py", "sight.py")}


def imports_of(path: Path) -> set[str]:
    """Every module (and from-imported name) the file imports, with relative imports resolved."""
    parts = list(path.relative_to(ROOT).with_suffix("").parts)
    package = parts[1:-1]  # drop the workspace folder ("host") and the file name
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            module = ".".join([*base, *([node.module] if node.module else [])])
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def test_nothing_outside_the_tests_imports_the_new_modules() -> None:
    sources = [
        path
        for top in ("host/updraft_host", "engine/updraft", "shared", "bench", "scripts")
        for path in (ROOT / top).rglob("*.py")
        if "tests" not in path.parts and path not in NEW_FILES
    ]
    assert ROOT / "host" / "updraft_host" / "__main__.py" in sources

    for path in sources:
        assert not imports_of(path) & NEW, path
        text = path.read_text(encoding="utf-8-sig")
        assert not any(name in text for name in ("capture.mask", "capture.sight")), path  # by string


def test_the_new_modules_cannot_capture_send_or_write() -> None:
    allowed = {"__future__", "io", "dataclasses", "collections", "typing", "numpy", "PIL"}
    allowed |= {"updraft_protocol", "updraft_host"}
    for path in NEW_FILES:
        imported = imports_of(path)
        assert {name.split(".")[0] for name in imported} <= allowed, path
        assert {n for n in imported if n.startswith("updraft_host")} <= {
            "updraft_host.capture.mask",
            "updraft_host.capture.mask.MaskedFrame",
            "updraft_host.capture.mask.SightRefused",
        }
        assert "PIL.ImageGrab" not in imported
        calls = {n.func.id for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                 if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}  # fmt: skip
        assert not calls & {"open", "print", "eval", "exec", "__import__"}, path


def test_the_frame_type_is_frozen() -> None:
    frame: MaskedFrame = encode_masked(white(10, 10), (0, 0), [])
    with pytest.raises(AttributeError):
        frame.origin = (1, 1)  # type: ignore[misc]


def test_inv4_a_point_whose_click_would_hit_another_control_is_refused() -> None:
    frame = encode_masked(white(400, 200), (0, 0), [])
    pane, delete = element("e1", (0, 0, 400, 200)), element("e2", (180, 80, 220, 120))
    with pytest.raises(SightRefused):
        element_at(frame, 10, 10, [pane, delete])
    assert element_at(frame, 190, 90, [pane, delete]) is delete


@pytest.mark.parametrize("rect", [(500, 10, 520, 30), (10, 500, 30, 520), (-30, 10, 0, 30)])
def test_inv8_no_image_when_a_password_field_misses_the_picture(rect: Rect) -> None:
    with pytest.raises(SightRefused):
        encode_masked(white(400, 200), (0, 0), [rect])


def test_inv8_an_image_with_transparency_is_refused() -> None:
    with pytest.raises(SightRefused):
        encode_masked(Image.new("RGBA", (20, 20)), (0, 0), [])


def test_inv8_only_the_masking_function_makes_a_frame() -> None:
    host = Path(__file__).resolve().parents[2] / "updraft_host"
    makers = [p.name for p in host.rglob("*.py") if "MaskedFrame(" in p.read_text(encoding="utf-8")]
    assert makers == ["mask.py"]
