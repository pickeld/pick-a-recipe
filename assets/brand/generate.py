"""Regenerates the app icon masters and the Android launcher icons.

Run from the repository root (needs Pillow):

    python assets/brand/generate.py

The icon is drawn here as vector shapes: a chef hat with a robot eye, and a
robot arm holding a recipe card, on #0a0a0a. One shape list feeds the SVG
masters, the Android vector drawables and every raster size (drawn at 4x and
downsampled with Lanczos), so nothing is upscaled.
"""

from __future__ import annotations

import math
import os

from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BRAND = os.path.join(ROOT, "assets", "brand")
RES = os.path.join(ROOT, "mobile", "android", "app", "src", "main", "res")
STORE = os.path.join(ROOT, "docs", "store")

BACKGROUND = "#0A0A0A"  # the PWA theme_color (ui/frontend/vite.config.ts)
CANVAS = 108  # adaptive icon canvas, dp; the 66 dp circle around its centre is always visible
SAFE_RADIUS = 33
FIT_RADIUS = 31.5  # the subject's farthest point from the centre, with room to spare
OPAQUE_FIT = 0.40  # opaque icons (iOS, Play, legacy): farthest point at 40% of the side

HAT = "#FFFFFF"
HAT_SHADE = "#E6E3F7"
EYE_RING = "#3B3F58"
EYE_LENS = "#6366F1"  # the app's brand colour (res/values/colors.xml)
EYE_PUPIL = "#1E1B4B"
ARM = "#9AA3B8"
JOINT = "#6B7390"
CARD = "#FFF3D6"
CARD_EDGE = "#E2BE7A"
CARD_INK = "#A9824A"

# Shapes in design units; fit() scales and centres them. Kinds: circle (cx, cy, r),
# rect (l, t, r, b, corner), line (x1, y1, x2, y2, width; round caps), and
# card (cx, cy, w, h, corner, degrees, [inner shapes relative to the card centre]).
SHAPES = [
    ("line", (60, 60, 70, 69, 4.2), ARM),
    ("line", (70, 69, 77, 57, 4.2), ARM),
    ("circle", (70, 69, 3.1), JOINT),
    ("circle", (60, 60, 3.1), JOINT),
    ("card", (79, 43, 18, 23, 2.2, 14, [
        ("rect", (-9, -11.5, 9, 11.5, 2.2), CARD_EDGE),
        ("rect", (-7.6, -10.1, 7.6, 10.1, 1.4), CARD),
        ("line", (-4.5, -6, 4.5, -6, 1.6), CARD_INK),
        ("line", (-4.5, -2.5, 2, -2.5, 1.6), CARD_INK),
        ("line", (-1.5, 1.5, -1.5, 7.5, 1.5), CARD_INK),  # fork handle
        ("line", (-3.4, 1.5, -3.4, 4, 1.1), CARD_INK),
        ("line", (0.4, 1.5, 0.4, 4, 1.1), CARD_INK),
        ("line", (-3.4, 4, 0.4, 4, 1.1), CARD_INK),
        ("line", (3.5, 1.5, 3.5, 7.5, 1.5), CARD_INK),  # knife
    ]), None),
    ("circle", (77, 57, 2.8), JOINT),
    ("circle", (34, 43, 10), HAT_SHADE),
    ("circle", (58, 43, 10), HAT_SHADE),
    ("circle", (46, 35.5, 12), HAT_SHADE),
    ("circle", (35, 42, 9), HAT),
    ("circle", (57, 42, 9), HAT),
    ("circle", (46, 34.5, 11), HAT),
    ("rect", (30, 41, 62, 63, 2), HAT),
    ("rect", (30, 60, 62, 69, 2.5), HAT_SHADE),
    ("circle", (46, 51, 8.2), EYE_RING),
    ("circle", (46, 51, 5.6), EYE_LENS),
    ("circle", (46, 51, 2.5), EYE_PUPIL),
    ("circle", (44.2, 49.2, 1.3), HAT),
]

# The themed-icon layer (Android 13+): the same hat and card as one-colour silhouettes,
# without the eye or arm details, which would not read in one tint.
MONO_SHAPES = [
    ("circle", (35, 42, 9), "#000"),
    ("circle", (57, 42, 9), "#000"),
    ("circle", (46, 34.5, 11), "#000"),
    # The hat body with the robot eye cut out, so the silhouette still reads as this hat.
    ("holed", (("rect", (30, 41, 62, 58, 0)), [("circle", (46, 51, 5.2)), ("circle", (46, 51, 2.2), "fill")]), "#000"),
    ("rect", (30, 61, 62, 69, 2.5), "#000"),
    ("line", (62, 64, 70, 69, 4.2), "#000"),
    ("line", (70, 69, 77, 57, 4.2), "#000"),
    ("card", (79, 43, 18, 23, 2.2, 14, [
        ("holed", (("rect", (-9, -11.5, 9, 11.5, 2.2)), [
            ("rect", (-5.5, -7.2, 5.5, -4.8, 1.2)),
            ("rect", (-5.5, -3.2, 2.5, -0.8, 1.2)),
            ("rect", (-5.5, 0.8, 5.5, 3.2, 1.2)),
        ]), "#000"),
    ]), None),
]


def rotate(x, y, degrees):
    a = math.radians(degrees)
    return x * math.cos(a) - y * math.sin(a), x * math.sin(a) + y * math.cos(a)


def extreme_points(shapes):
    """Points on each shape's outline, enough to bound its distance from any centre."""
    for kind, p, _ in shapes:
        if kind == "circle":
            cx, cy, r = p
            yield from ((cx + r * math.cos(t / 16 * math.pi), cy + r * math.sin(t / 16 * math.pi)) for t in range(32))
        elif kind == "rect":
            l, t, r, b, _ = p
            yield from ((l, t), (r, t), (l, b), (r, b))
        elif kind == "line":
            x1, y1, x2, y2, w = p
            for x, y in ((x1, y1), (x2, y2)):
                yield from ((x + w / 2 * math.cos(t / 8 * math.pi), y + w / 2 * math.sin(t / 8 * math.pi)) for t in range(16))
        elif kind == "holed":
            yield from extreme_points([(p[0][0], p[0][1], None)])
        elif kind == "card":
            cx, cy, w, h, _, deg, _ = p
            for dx, dy in ((-w / 2, -h / 2), (w / 2, -h / 2), (-w / 2, h / 2), (w / 2, h / 2)):
                rx, ry = rotate(dx, dy, deg)
                yield cx + rx, cy + ry


def fit(shapes, radius, size):
    """Scale and offset so the subject's smallest enclosing circle (approximated) has [radius], centred in [size]."""
    pts = list(extreme_points(shapes))
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    for _ in range(200):  # nudge the centre towards the farthest point: a cheap minimal enclosing circle
        far = max(pts, key=lambda q: math.hypot(q[0] - cx, q[1] - cy))
        cx, cy = cx + (far[0] - cx) * 0.02, cy + (far[1] - cy) * 0.02
    r = max(math.hypot(x - cx, y - cy) for x, y in pts)
    s = radius / r
    return s, size / 2 - cx * s, size / 2 - cy * s


# ---- raster -------------------------------------------------------------------

def draw(img, shapes, s, tx, ty):
    d = ImageDraw.Draw(img)
    for kind, p, colour in shapes:
        if kind == "circle":
            cx, cy, r = p
            d.ellipse(((cx - r) * s + tx, (cy - r) * s + ty, (cx + r) * s + tx, (cy + r) * s + ty), fill=colour)
        elif kind == "rect":
            l, t, r, b, k = p
            d.rounded_rectangle((l * s + tx, t * s + ty, r * s + tx, b * s + ty), radius=k * s, fill=colour)
        elif kind == "line":
            x1, y1, x2, y2, w = p
            a, b = (x1 * s + tx, y1 * s + ty), (x2 * s + tx, y2 * s + ty)
            d.line((a, b), fill=colour, width=max(1, round(w * s)))
            for x, y in (a, b):
                rr = w * s / 2
                d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=colour)
        elif kind == "holed":
            # The outer shape in [colour], minus each inner shape; an inner tagged "fill"
            # is painted back (a pupil inside a cut-out eye).
            mask = Image.new("L", img.size, 0)
            outer, inners = p
            draw_mask(mask, outer, s, tx, ty, 255)
            for inner in inners:
                draw_mask(mask, inner, s, tx, ty, 255 if len(inner) > 2 else 0)
            img.paste(Image.new("RGBA", img.size, colour), (0, 0), mask)
        elif kind == "card":
            cx, cy, w, h, _, deg, inner = p
            side = math.ceil(math.hypot(w, h) * s) + 4
            layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
            draw(layer, inner, s, side / 2, side / 2)
            layer = layer.rotate(-deg, resample=Image.BICUBIC, center=(side / 2, side / 2))
            img.alpha_composite(layer, (round(cx * s + tx - side / 2), round(cy * s + ty - side / 2)))


def draw_mask(mask, shape, s, tx, ty, value):
    kind, p = shape[0], shape[1]
    d = ImageDraw.Draw(mask)
    if kind == "circle":
        cx, cy, r = p
        d.ellipse(((cx - r) * s + tx, (cy - r) * s + ty, (cx + r) * s + tx, (cy + r) * s + ty), fill=value)
    else:
        l, t, r, b, k = p
        d.rounded_rectangle((l * s + tx, t * s + ty, r * s + tx, b * s + ty), radius=k * s, fill=value)


def render(shapes, size, radius_frac, background=None, mask=None):
    big = size * 4
    s, tx, ty = fit(shapes, radius_frac * big, big)
    img = Image.new("RGBA", (big, big), background or (0, 0, 0, 0))
    draw(img, shapes, s, tx, ty)
    if mask:
        m = Image.new("L", (big, big), 0)
        md = ImageDraw.Draw(m)
        if mask == "circle":
            md.ellipse((0, 0, big - 1, big - 1), fill=255)
        else:
            md.rounded_rectangle((0, 0, big - 1, big - 1), radius=big * 0.18, fill=255)
        img.putalpha(m)
    return img.resize((size, size), Image.LANCZOS)


# ---- vector -------------------------------------------------------------------

def num(v):
    return f"{v:.3f}".rstrip("0").rstrip(".")


def rect_path(l, t, r, b, k):
    if k == 0:
        return f"M{num(l)},{num(t)}H{num(r)}V{num(b)}H{num(l)}Z"
    return (f"M{num(l + k)},{num(t)}H{num(r - k)}A{num(k)},{num(k)} 0 0 1 {num(r)},{num(t + k)}"
            f"V{num(b - k)}A{num(k)},{num(k)} 0 0 1 {num(r - k)},{num(b)}H{num(l + k)}"
            f"A{num(k)},{num(k)} 0 0 1 {num(l)},{num(b - k)}V{num(t + k)}A{num(k)},{num(k)} 0 0 1 {num(l + k)},{num(t)}Z")


def circle_path(cx, cy, r):
    return (f"M{num(cx - r)},{num(cy)}A{num(r)},{num(r)} 0 1 1 {num(cx + r)},{num(cy)}"
            f"A{num(r)},{num(r)} 0 1 1 {num(cx - r)},{num(cy)}Z")


def shape_path(shape):
    return circle_path(*shape[1]) if shape[0] == "circle" else rect_path(*shape[1])


def vector_items(shapes):
    """(kind, data) items: ('path', (d, fill)), ('stroke', (d, colour, width)) or ('group', (cx, cy, deg, items))."""
    for kind, p, colour in shapes:
        if kind == "circle":
            yield "path", (circle_path(*p), colour)
        elif kind == "rect":
            yield "path", (rect_path(*p), colour)
        elif kind == "line":
            x1, y1, x2, y2, w = p
            yield "stroke", (f"M{num(x1)},{num(y1)}L{num(x2)},{num(y2)}", colour, w)
        elif kind == "holed":
            outer, inners = p
            parts = [shape_path(outer)] + [shape_path(i) for i in inners if len(i) == 2]
            yield "evenodd", ("".join(parts), colour)
            for i in inners:
                if len(i) > 2:
                    yield "path", (shape_path(i), colour)
        elif kind == "card":
            cx, cy, _, _, _, deg, inner = p
            yield "group", (cx, cy, deg, list(vector_items(inner)))


def svg(shapes, size_px, radius, background=None):
    s, tx, ty = fit(shapes, radius, CANVAS)

    def emit(items, indent):
        out = []
        for kind, data in items:
            if kind == "path":
                out.append(f'{indent}<path fill="{data[1]}" d="{data[0]}"/>')
            elif kind == "evenodd":
                out.append(f'{indent}<path fill="{data[1]}" fill-rule="evenodd" d="{data[0]}"/>')
            elif kind == "stroke":
                out.append(f'{indent}<path fill="none" stroke="{data[1]}" stroke-width="{num(data[2])}" stroke-linecap="round" d="{data[0]}"/>')
            else:
                cx, cy, deg, inner = data
                out.append(f'{indent}<g transform="translate({num(cx)} {num(cy)}) rotate({num(deg)})">')
                out += emit(inner, indent + "  ")
                out.append(f"{indent}</g>")
        return out

    lines = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {CANVAS} {CANVAS}" width="{size_px}" height="{size_px}">',
             "  <!-- Generated by generate.py; edit the shapes there. -->"]
    if background:
        lines.append(f'  <rect width="{CANVAS}" height="{CANVAS}" fill="{background}"/>')
    lines.append(f'  <g transform="translate({num(tx)} {num(ty)}) scale({num(s)})">')
    lines += emit(list(vector_items(shapes)), "    ")
    lines += ["  </g>", "</svg>", ""]
    return "\n".join(lines)


def vector_drawable(shapes, radius, comment):
    s, tx, ty = fit(shapes, radius, CANVAS)

    def colour(c):
        return "#FF" + c[1:].upper() if len(c) == 7 else "#FF000000"

    def emit(items, indent):
        out = []
        for kind, data in items:
            if kind == "path":
                out.append(f'{indent}<path android:fillColor="{colour(data[1])}" android:pathData="{data[0]}" />')
            elif kind == "evenodd":
                out.append(f'{indent}<path android:fillColor="{colour(data[1])}" android:fillType="evenOdd" android:pathData="{data[0]}" />')
            elif kind == "stroke":
                out.append(f'{indent}<path android:strokeColor="{colour(data[1])}" android:strokeWidth="{num(data[2])}"'
                           f' android:strokeLineCap="round" android:pathData="{data[0]}" />')
            else:
                cx, cy, deg, inner = data
                out.append(f'{indent}<group android:translateX="{num(cx)}" android:translateY="{num(cy)}" android:rotation="{num(deg)}">')
                out += emit(inner, indent + "    ")
                out.append(f"{indent}</group>")
        return out

    lines = ['<?xml version="1.0" encoding="utf-8"?>',
             f"<!-- Generated by assets/brand/generate.py; edit there. {comment} -->",
             '<vector xmlns:android="http://schemas.android.com/apk/res/android"',
             f'    android:width="{CANVAS}dp"', f'    android:height="{CANVAS}dp"',
             f'    android:viewportWidth="{CANVAS}"', f'    android:viewportHeight="{CANVAS}">',
             f'    <group android:translateX="{num(tx)}" android:translateY="{num(ty)}" android:scaleX="{num(s)}" android:scaleY="{num(s)}">']
    lines += emit(list(vector_items(shapes)), "        ")
    lines += ["    </group>", "</vector>", ""]
    return "\n".join(lines)


def write(path, text):
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def main() -> None:
    # Masters, shared with iOS and Play.
    write(os.path.join(BRAND, "icon.svg"), svg(SHAPES, 1024, OPAQUE_FIT * CANVAS, BACKGROUND))
    write(os.path.join(BRAND, "icon-foreground.svg"), svg(SHAPES, 1024, FIT_RADIUS))
    write(os.path.join(BRAND, "icon-monochrome.svg"), svg(MONO_SHAPES, 432, FIT_RADIUS))
    render(SHAPES, 1024, FIT_RADIUS / CANVAS).save(os.path.join(BRAND, "icon-foreground-1024.png"), optimize=True)
    render(SHAPES, 1024, OPAQUE_FIT, BACKGROUND).convert("RGB").save(os.path.join(BRAND, "icon-1024.png"), optimize=True)
    # Play asks for a 32-bit PNG: RGBA, fully opaque.
    render(SHAPES, 512, OPAQUE_FIT, BACKGROUND).save(os.path.join(STORE, "play-icon-512.png"), optimize=True)

    # Android: vector adaptive layers, and the legacy 48 dp PNGs.
    write(os.path.join(RES, "drawable", "ic_launcher_foreground.xml"),
          vector_drawable(SHAPES, FIT_RADIUS, "Adaptive icon foreground."))
    write(os.path.join(RES, "drawable", "ic_launcher_monochrome.xml"),
          vector_drawable(MONO_SHAPES, FIT_RADIUS, "Themed-icon layer (API 33+)."))
    for name, density in {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}.items():
        folder = os.path.join(RES, f"mipmap-{name}")
        os.makedirs(folder, exist_ok=True)
        size = round(48 * density)
        render(SHAPES, size, OPAQUE_FIT, BACKGROUND, "rounded").save(os.path.join(folder, "ic_launcher.png"), optimize=True)
        render(SHAPES, size, OPAQUE_FIT, BACKGROUND, "circle").save(os.path.join(folder, "ic_launcher_round.png"), optimize=True)
        stale = os.path.join(folder, "ic_launcher_foreground.png")
        if os.path.exists(stale):
            os.remove(stale)


if __name__ == "__main__":
    main()
