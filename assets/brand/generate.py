"""Regenerates the app icon masters and the Android launcher icons from the PWA icon.

Run from the repository root (needs Pillow):

    python assets/brand/generate.py

The source is the PWA icon art, ui/static/icons/icon-512x512.png (the same picture as
icon-192x192.png, at the largest size we have): a chef hat with a robot eye and arm, video
cards and a Tandoor / Mealie box, on a transparent background. Every output places it on
white, centred on its smallest enclosing circle so nothing is clipped by a launcher mask.
"""

from __future__ import annotations

import json
import math
import os
import shutil

from PIL import Image, ImageChops, ImageDraw

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SOURCE = os.path.join(ROOT, "ui", "static", "icons", "icon-512x512.png")
BRAND = os.path.join(ROOT, "assets", "brand")
RES = os.path.join(ROOT, "mobile", "android", "app", "src", "main", "res")
STORE = os.path.join(ROOT, "docs", "store")
WEB_PUBLIC = os.path.join(ROOT, "ui", "frontend", "public")
IOS_ICONSET = os.path.join(ROOT, "mobile", "ios", "PickARecipe", "Resources", "Assets.xcassets", "AppIcon.appiconset")

BACKGROUND = (255, 255, 255, 255)  # the art is drawn for a light background
CANVAS = 108  # adaptive icon canvas, dp; the 66 dp circle around its centre is always visible
FIT_RADIUS = 32  # the subject's farthest point from the centre, dp, inside the 33 dp safe radius
OPAQUE_FIT = 0.42  # opaque icons (iOS, Play, legacy): farthest point at 42% of the side
DENSITIES = {"mdpi": 1, "hdpi": 1.5, "xhdpi": 2, "xxhdpi": 3, "xxxhdpi": 4}


def subject():
    """The art cropped to its visible pixels, and its enclosing circle (cx, cy, r) in crop pixels."""
    art = Image.open(SOURCE).convert("RGBA")
    alpha = art.getchannel("A").point(lambda v: 255 if v > 24 else 0)
    art = art.crop(alpha.getbbox())
    alpha = alpha.crop(alpha.getbbox())
    w, h = art.size
    data = alpha.load()
    pts = [(x + 0.5, y + 0.5) for y in range(h) for x in range(w) if data[x, y]]
    # Only the outline matters for the enclosing circle; keep each row's ends.
    rows = {}
    for x, y in pts:
        lo, hi = rows.get(y, (x, x))
        rows[y] = (min(lo, x), max(hi, x))
    pts = [p for y, (lo, hi) in rows.items() for p in ((lo, y), (hi, y))]
    cx, cy = w / 2, h / 2
    for _ in range(400):  # nudge the centre towards the farthest point: a cheap minimal enclosing circle
        far = max(pts, key=lambda q: math.hypot(q[0] - cx, q[1] - cy))
        cx, cy = cx + (far[0] - cx) * 0.01, cy + (far[1] - cy) * 0.01
    r = max(math.hypot(x - cx, y - cy) for x, y in pts)
    return art, (cx, cy, r)


def render(art, circle, size, radius_frac, background=None, mask=None):
    """The art scaled so its enclosing circle has radius radius_frac * size, centred in a size x size image."""
    cx, cy, r = circle
    s = radius_frac * size / r
    scaled = art.resize((max(1, round(art.width * s)), max(1, round(art.height * s))), Image.Resampling.LANCZOS)
    img = Image.new("RGBA", (size, size), background or (0, 0, 0, 0))
    img.alpha_composite(scaled, (round(size / 2 - cx * s), round(size / 2 - cy * s)))
    if mask:
        big = size * 4
        m = Image.new("L", (big, big), 0)
        d = ImageDraw.Draw(m)
        if mask == "circle":
            d.ellipse((0, 0, big - 1, big - 1), fill=255)
        else:
            d.rounded_rectangle((0, 0, big - 1, big - 1), radius=big * 0.18, fill=255)
        img.putalpha(m.resize((size, size), Image.Resampling.LANCZOS))
    return img


def monochrome(art):
    """The themed-icon layer (Android 13+): the art as one-colour line work. The launcher tints it,
    so only alpha matters: dark outlines stay solid, light fills such as the white hat fade out."""
    ink = art.convert("L").point(lambda v: max(0, min(255, round((225 - v) * 255 / 120))))
    out = Image.new("RGBA", art.size, (0, 0, 0, 0))
    out.putalpha(ImageChops.multiply(ink, art.getchannel("A")))
    return out


def square(art, size):
    """The art cropped to its visible pixels, padded to a square and scaled to size: a browser-tab icon,
    where the whole canvas should be used."""
    side = max(art.size)
    img = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    img.alpha_composite(art, ((side - art.width) // 2, (side - art.height) // 2))
    return img.resize((size, size), Image.Resampling.LANCZOS)


def remove(path):
    if os.path.exists(path):
        os.remove(path)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2)
        fh.write("\n")


def main() -> None:
    art, circle = subject()
    mono = monochrome(art)

    # Masters, shared with iOS and Play.
    render(art, circle, 1024, FIT_RADIUS / CANVAS).save(os.path.join(BRAND, "icon-foreground-1024.png"), optimize=True)
    render(art, circle, 1024, OPAQUE_FIT, BACKGROUND).convert("RGB").save(os.path.join(BRAND, "icon-1024.png"), optimize=True)
    # Play asks for a 32-bit PNG: RGBA, fully opaque.
    render(art, circle, 512, OPAQUE_FIT, BACKGROUND).save(os.path.join(STORE, "play-icon-512.png"), optimize=True)

    # Web: the PWA icons the React build ships are the Flask ones; the tab icon and the iOS home-screen icon.
    icons = os.path.join(WEB_PUBLIC, "icons")
    os.makedirs(icons, exist_ok=True)
    for name in sorted(os.listdir(os.path.dirname(SOURCE))):
        if name.endswith(".png"):
            shutil.copyfile(os.path.join(os.path.dirname(SOURCE), name), os.path.join(icons, name))
    square(art, 256).save(os.path.join(WEB_PUBLIC, "favicon.ico"), sizes=[(16, 16), (32, 32), (48, 48)])
    square(art, 96).save(os.path.join(WEB_PUBLIC, "favicon-96x96.png"), optimize=True)
    render(art, circle, 180, OPAQUE_FIT, BACKGROUND).convert("RGB").save(
        os.path.join(WEB_PUBLIC, "apple-touch-icon.png"), optimize=True)

    # iOS: one 1024 px icon in the asset catalog, which Xcode scales for every size.
    os.makedirs(IOS_ICONSET, exist_ok=True)
    shutil.copyfile(os.path.join(BRAND, "icon-1024.png"), os.path.join(IOS_ICONSET, "icon-1024.png"))
    write_json(os.path.join(IOS_ICONSET, "Contents.json"), {
        "images": [{"filename": "icon-1024.png", "idiom": "universal", "platform": "ios", "size": "1024x1024"}],
        "info": {"author": "xcode", "version": 1},
    })
    write_json(os.path.join(os.path.dirname(IOS_ICONSET), "Contents.json"), {"info": {"author": "xcode", "version": 1}})

    # Android: the adaptive foreground and themed layer per density (108 dp), and the legacy 48 dp PNGs.
    for name, density in DENSITIES.items():
        folder = os.path.join(RES, f"mipmap-{name}")
        os.makedirs(folder, exist_ok=True)
        render(art, circle, round(CANVAS * density), FIT_RADIUS / CANVAS).save(
            os.path.join(folder, "ic_launcher_foreground.png"), optimize=True)
        render(mono, circle, round(CANVAS * density), FIT_RADIUS / CANVAS).save(
            os.path.join(folder, "ic_launcher_monochrome.png"), optimize=True)
        size = round(48 * density)
        render(art, circle, size, OPAQUE_FIT, BACKGROUND, "rounded").save(os.path.join(folder, "ic_launcher.png"), optimize=True)
        render(art, circle, size, OPAQUE_FIT, BACKGROUND, "circle").save(os.path.join(folder, "ic_launcher_round.png"), optimize=True)

    # Outputs of the old vector icon, and the Vite starter favicon the web used to ship.
    remove(os.path.join(WEB_PUBLIC, "favicon.svg"))
    for stale in ("icon.svg", "icon-foreground.svg", "icon-monochrome.svg"):
        remove(os.path.join(BRAND, stale))
    for stale in ("ic_launcher_foreground.xml", "ic_launcher_monochrome.xml"):
        remove(os.path.join(RES, "drawable", stale))


if __name__ == "__main__":
    main()
