"""Draw the DiskSprite mascot once and export it for Windows and Android.

Needs Pillow and rsvg-convert (librsvg). Run from the repository root:
    python make_icon.py
"""
import io
import math
import subprocess
from pathlib import Path

from PIL import Image

SIZE = 108  # Android adaptive icon grid. The safe circle has radius 33.
RES = Path("android/app/src/main/res")

TEAL, TEAL_RAY = "#4F8A87", "#619A95"
CREAM, INK = "#FAF0DA", "#3B2E2A"
CORAL, CORAL_DEEP = "#D67E66", "#B9604B"
MUSTARD, ROSE = "#E2B65A", "#E3A796"


def circle(cx, cy, r):
    return f"M{cx - r:.2f},{cy:.2f}a{r},{r} 0 1,0 {2 * r},0a{r},{r} 0 1,0 {-2 * r},0Z"


def ring_half(cx, cy, rx, ry, tilt, front):
    """Half of a tilted ellipse: the front passes over the disk, the back under it."""
    a = math.radians(tilt)
    dx, dy = rx * math.cos(a), rx * math.sin(a)
    return (f"M{cx - dx:.2f},{cy - dy:.2f}A{rx},{ry} {tilt} 0,{0 if front else 1} "
            f"{cx + dx:.2f},{cy + dy:.2f}")


def ring_behind(cx, cy, rx, ry, tilt, disk):
    """The parts of the back half that stay visible beside the disk."""
    a, parts, pen = math.radians(tilt), [], "M"
    for i in range(61):
        t = math.pi + math.pi * i / 60
        x, y = rx * math.cos(t), ry * math.sin(t)
        px, py = cx + x * math.cos(a) - y * math.sin(a), cy + x * math.sin(a) + y * math.cos(a)
        if math.hypot(px - disk[0], py - disk[1]) < disk[2]:
            pen = "M"
            continue
        parts.append(f"{pen}{px:.2f},{py:.2f}")
        pen = "L"
    return "".join(parts)


def star(cx, cy, outer, inner, points):
    pts = []
    for i in range(points * 2):
        r = outer if i % 2 == 0 else inner
        a = math.pi * i / points - math.pi / 2
        pts.append(f"{cx + r * math.cos(a):.2f},{cy + r * math.sin(a):.2f}")
    return "M" + "L".join(pts) + "Z"


def rays(cx, cy, count, reach):
    out = []
    for i in range(count):
        a, b = (math.tau * (i + o) / count for o in (0, 0.5))
        out.append(f"M{cx},{cy}L{cx + reach * math.cos(a):.2f},{cy + reach * math.sin(a):.2f}"
                   f"L{cx + reach * math.cos(b):.2f},{cy + reach * math.sin(b):.2f}Z")
    return "".join(out)


def fill(d, color):
    return {"d": d, "fill": color}


def line(d, color, width):
    return {"d": d, "stroke": color, "width": width}


CX, CY = 54, 57
RING = (CX, CY + 7.5, 31, 8.5, -14)

BACKGROUND = [fill("M0,0H108V108H0Z", TEAL), fill(rays(CX, CY, 14, 90), TEAL_RAY)]
SPRITE = [
    line(ring_half(*RING, front=False), MUSTARD, 3.6),
    line("M54,37L58.5,27.5", CREAM, 2.2),
    fill(star(59.5, 26, 6.6, 2.5, 4), MUSTARD),
    fill(circle(CX, CY, 21.5), CREAM),
    fill(circle(CX, CY, 19), CORAL),
    line(circle(CX, CY, 16.6), CORAL_DEEP, 1),
    fill(circle(CX, CY, 14.2), CREAM),
    fill("M46.6,54a2.5,3.7 0 1,0 5,0a2.5,3.7 0 1,0 -5,0Z", INK),
    fill("M56.4,54a2.5,3.7 0 1,0 5,0a2.5,3.7 0 1,0 -5,0Z", INK),
    fill(circle(50, 52.4, 1), CREAM),
    fill(circle(59.8, 52.4, 1), CREAM),
    fill(circle(44.9, 59.2, 1.9), ROSE),
    fill(circle(63.1, 59.2, 1.9), ROSE),
    line("M49.8,60.2A5,4.6 0 0,0 58.2,60.2", INK, 1.8),
    line(ring_half(*RING, front=True), MUSTARD, 3.6),
    fill(circle(27.2, 66.2, 3.4), CREAM),
]
# Themed icons use only the shape, so the face is cut out of a solid disk.
MONOCHROME = [
    line(ring_behind(*RING, disk=(CX, CY, 19)), "#000000", 3.6),
    line("M54,37L58.5,27.5", "#000000", 2.2),
    fill(star(59.5, 26, 6.6, 2.5, 4), "#000000"),
    {"d": circle(CX, CY, 20) + "M46.4,54a2.8,4 0 1,0 5.6,0a2.8,4 0 1,0 -5.6,0Z"
          + "M56,54a2.8,4 0 1,0 5.6,0a2.8,4 0 1,0 -5.6,0Z"
          + "M48.6,60A5.6,5.4 0 0,0 59.4,60Z", "fill": "#000000", "evenodd": True},
    line(ring_half(*RING, front=True), "#000000", 3.6),
]


def svg(shapes, view=(0, 0, SIZE, SIZE), clip=""):
    body = []
    for s in shapes:
        if "fill" in s:
            rule = ' fill-rule="evenodd"' if s.get("evenodd") else ""
            body.append(f'<path d="{s["d"]}" fill="{s["fill"]}"{rule}/>')
        else:
            body.append(f'<path d="{s["d"]}" fill="none" stroke="{s["stroke"]}" '
                        f'stroke-width="{s["width"]}" stroke-linecap="round"/>')
    inner = "\n".join(body)
    if clip:
        inner = f'<clipPath id="c">{clip}</clipPath><g clip-path="url(#c)">\n{inner}\n</g>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{" ".join(map(str, view))}">\n'
            f"{inner}\n</svg>\n")


def vector(shapes):
    out = ['<vector xmlns:android="http://schemas.android.com/apk/res/android"',
           '    android:width="108dp" android:height="108dp"',
           '    android:viewportWidth="108" android:viewportHeight="108">']
    for s in shapes:
        if "fill" in s:
            rule = ' android:fillType="evenOdd"' if s.get("evenodd") else ""
            out.append(f'    <path android:fillColor="{s["fill"]}"{rule} android:pathData="{s["d"]}" />')
        else:
            out.append(f'    <path android:strokeColor="{s["stroke"]}" android:strokeWidth="{s["width"]}" '
                       f'android:strokeLineCap="round" android:pathData="{s["d"]}" />')
    return "\n".join(out + ["</vector>", ""])


def render(markup, px):
    png = subprocess.run(["rsvg-convert", "-w", str(px), "-h", str(px)],
                         input=markup.encode(), capture_output=True, check=True).stdout
    return Image.open(io.BytesIO(png)).convert("RGBA")


def main():
    crop = (18, 18, 72, 72)  # What a launcher shows of the adaptive icon.
    square = svg(BACKGROUND + SPRITE, crop, '<rect x="18" y="18" width="72" height="72" rx="16"/>')
    disk = svg(BACKGROUND + SPRITE, crop, '<circle cx="54" cy="54" r="36"/>')
    Path("assets").mkdir(exist_ok=True)
    Path("assets/icon.svg").write_text(square, encoding="utf-8")
    render(square, 512).save("assets/icon.png", optimize=True)
    render(svg(SPRITE, (20, 18, 68, 68)), 84).save("assets/sprite.png", optimize=True)

    sizes = [16, 24, 32, 48, 64, 128, 256]
    frames = [render(square, s) for s in sizes]
    frames[-1].save("disksprite.ico", format="ICO", sizes=[(s, s) for s in sizes], append_images=frames[:-1])

    for name, shapes in (("background", BACKGROUND), ("foreground", SPRITE), ("monochrome", MONOCHROME)):
        (RES / f"drawable/ic_launcher_{name}.xml").write_text(vector(shapes), encoding="utf-8")
    for density, px in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
        render(square, px).save(RES / f"mipmap-{density}/ic_launcher.webp", lossless=True)
        render(disk, px).save(RES / f"mipmap-{density}/ic_launcher_round.webp", lossless=True)
    print("Exported the DiskSprite icon")


if __name__ == "__main__":
    main()
