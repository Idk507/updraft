"""Draw the app icon (the same mark as the tray icon) and save it as a multi-size .ico."""

import sys

from PIL import Image, ImageDraw


def main(path: str) -> None:
    scale = 4  # draw big, shrink for smooth edges
    size = 256 * scale
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    unit = size / 64

    def at(x: float, y: float) -> tuple[float, float]:
        return (x * unit, y * unit)

    draw.ellipse([at(2, 2), at(62, 62)], fill="#111111")
    width = int(6 * unit)
    for start, end in (((32, 46), (32, 19)), ((32, 18), (20, 31)), ((32, 18), (44, 31))):
        draw.line([at(*start), at(*end)], fill="#ffffff", width=width)
        for point in (start, end):
            x, y = at(*point)
            draw.ellipse([x - width / 2, y - width / 2, x + width / 2, y + width / 2], fill="#ffffff")
    image = image.resize((256, 256), Image.Resampling.LANCZOS)
    image.save(path, sizes=[(n, n) for n in (16, 20, 24, 32, 40, 48, 64, 128, 256)])


if __name__ == "__main__":
    main(sys.argv[1])
