"""Draw the icon: python icon/draw.py

Writes the SVG files next to this script, and the bitmaps for the program to desktop/icons. The
bitmaps need Microsoft Edge, which renders them, and Pillow.
"""

import io
import struct
import subprocess
import tempfile
from math import cos, dist, hypot, pi, radians, sin
from pathlib import Path

HERE = Path(__file__).resolve().parent
ICONS = HERE.parent / "desktop/icons"
EDGE = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"

# Three brush strokes around the centre, each with a thin one inside it as its shadow. A stroke
# follows an arc from its tip to its round head: radius, angles of tip and head, width, width left at
# the tip, part in which the brush lifts, lean (0 thins evenly, 1 keeps the outer edge on its circle)
# and belly (how much fuller the middle is).
LARGE = (8, -33), (61.5, -53, 154, 17, .36, .32, .8, .1), (40, -22, 147, 9, .38, .5, 0, 0)
# Up to 32 pixels the shadow would only blur, so there the stroke is bolder and alone.
SMALL = (7, -32), (60, -50, 162, 25, .4, .34, .8, 0)
# The tile from top to bottom and its rim, then the tip, the head and the shadow of a stroke.
COLOURS = {"black": ("#2c3139", "#191c21", "#fff", "#dde0e5", "#ffffff", "#b3bbc5"),
           "white": ("#ffffff", "#edf0f3", "#000", "#3f4349", "#15171b", "#707881")}


def stroke(offset, radius, tip, head, width, thin, lift, lean, belly, steps=180):
    """The outline of a stroke as points."""
    outer, inner = [], []
    for i in range(steps + 1):
        t = i / steps
        half = width / 2 * (thin + (1 - thin) * sin(min(1, t / lift) * pi / 2) ** .9)
        half *= 1 + belly * (sin(pi * max(0, (t - .12) / .88)) - .5)
        middle, a = radius + (width / 2 - half) * lean, radians(tip + (head - tip) * t)
        for edge, r in (outer, middle + half), (inner, middle - half):
            edge.append((offset[0] + r * sin(a), offset[1] - r * cos(a)))
    return outer + cap(outer[-1], inner[-1]) + inner[::-1] + cap(inner[0], outer[0])


def cap(a, b, steps=24):
    """Half a circle from one edge of the stroke to the other, clockwise."""
    x, y = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    dx, dy = a[0] - x, a[1] - y
    return [(x + dx * cos(k) - dy * sin(k), y + dx * sin(k) + dy * cos(k)) for k in (pi * i / steps for i in range(1, steps))]


def tile(left=8, size=240, corner=54):
    """The outline of Apple's icons, whose sides run into the corners without a break."""
    curve = [(1.52866, 0), (1.08849, 0, .8684, 0, .63149, .07491), (.37282, .16906, .16906, .37282, .07491, .63149), (0, .8684, 0, 1.08849, 0, 1.52866)]
    path = ""
    for turn in range(4):
        def at(x, y):
            x, y = size / 2 - x * corner, y * corner - size / 2
            for _ in range(turn):
                x, y = -y, x
            return f"{left + size / 2 + x:.2f} {left + size / 2 + y:.2f}"
        path += ("L" if turn else "M") + at(*curve[0]) + "".join("C" + " ".join(at(*c[i:i + 2]) for i in (0, 2, 4)) for c in curve[1:])
    return path + "Z"


def svg(colour, small=False, ground=True):
    top, bottom, rim, tip, head, shadow = COLOURS[colour]
    offset, *strokes = SMALL if small else LARGE
    shapes = [stroke(offset, *s) for s in strokes]
    scale = (124 if not ground else 106 if small else 91) / max(hypot(*p) for p in shapes[0])
    shapes = [[(x * scale, y * scale) for x, y in shape] for shape in shapes]
    paths = ["M" + "L".join(f"{x:.2f} {y:.2f}" for x, y in shape) + "Z" for shape in shapes]
    end = min(shapes[0], key=lambda p: hypot(*p))
    start = max(shapes[0], key=lambda p: dist(p, end))
    fills = [head if small else "url(#stroke)", shadow]
    arm = "".join(f'<path d="{path}" fill="{fill}"/>' for path, fill in zip(paths, fills))
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 256 256">', "<defs>",
             f'<linearGradient id="tile" x2="0" y2="1"><stop stop-color="{top}"/><stop offset="1" stop-color="{bottom}"/></linearGradient>' if ground else "",
             f'<linearGradient id="stroke" gradientUnits="userSpaceOnUse" x1="{start[0]:.1f}" y1="{start[1]:.1f}" x2="{end[0]:.1f}" y2="{end[1]:.1f}">'
             f'<stop stop-color="{tip}"/><stop offset=".6" stop-color="{head}"/></linearGradient>' if not small else "", "</defs>",
             f'<path d="{tile(0, 256, 57) if small else tile()}" fill="url(#tile)"/>' if ground else "",
             f'<path d="{tile(9, 238, 53.5)}" fill="none" stroke="{rim}" stroke-opacity=".1" stroke-width="2"/>' if ground and not small else "",
             '<g transform="translate(128 128)">', *(f'<g transform="rotate({120 * i})">{arm}</g>' for i in range(3)), "</g></svg>\n"]
    return "\n".join(filter(None, parts)).replace("<defs>\n</defs>\n", "")


def render(wanted):
    """Images of (SVG, size), drawn at exactly that size."""
    from PIL import Image

    with tempfile.TemporaryDirectory() as folder:
        folder, x, page = Path(folder), 0, ""
        for i, (text, size) in enumerate(wanted):
            (folder / f"{i}.svg").write_text(text, "utf-8")
            page += f'<img src="{i}.svg" style="position:absolute;top:0;left:{x}px;width:{size}px;height:{size}px">'
            x += size
        (folder / "page.html").write_text(f"<!doctype html><body>{page}", "utf-8")
        height = max(size for _, size in wanted)
        subprocess.run([EDGE, "--headless=new", "--hide-scrollbars", "--force-device-scale-factor=1", "--default-background-color=00000000",
                        f"--user-data-dir={folder / 'profile'}", f"--window-size={x},{height}", f"--screenshot={folder / 'page.png'}",
                        (folder / "page.html").as_uri()], check=True, timeout=60, stderr=subprocess.DEVNULL)
        sheet, x, found = Image.open(folder / "page.png").convert("RGBA"), 0, []
        for _, size in wanted:
            found.append(sheet.crop((x, 0, x + size, size)))
            x += size
    return found


def png(image):
    stream = io.BytesIO()
    image.save(stream, "PNG", optimize=True)
    return stream.getvalue()


def main():
    for colour in COLOURS:
        (HERE / f"{colour}.svg").write_text(svg(colour), "utf-8", newline="\n")
    sizes, tray = (16, 20, 24, 32, 40, 48, 64, 128, 256), (16, 20, 24, 32)
    images = render([(svg("black", size <= 32), size) for size in sizes]
                    # The tray has its own ground: white on a dark taskbar, black on a light one.
                    + [(svg(colour, True, False), size) for colour in COLOURS for size in tray])
    ICONS.mkdir(exist_ok=True)
    data = [png(image) for image in images]
    at, head = 6 + 16 * len(sizes), struct.pack("<3H", 0, 1, len(sizes))
    for size, part in zip(sizes, data):
        head += struct.pack("<4B2H2I", size % 256, size % 256, 0, 0, 1, 32, len(part), at)
        at += len(part)
    (ICONS / "icon.ico").write_bytes(head + b"".join(data[:len(sizes)]))
    names = [f"tray-{colour}-{size}.png" for colour in ("white", "black") for size in tray]
    for name, part in zip(names, data[len(sizes):]):
        (ICONS / name).write_bytes(part)


if __name__ == "__main__":
    main()
