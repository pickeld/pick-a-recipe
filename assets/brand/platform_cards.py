"""Redraws the video cards behind the chef's recipe card as one TikTok, one Instagram and one YouTube card.

The PWA art has three play-button cards. The front red one stays YouTube. The pink one behind
it turns black with the TikTok note, and the orange-to-purple one keeps its gradient and gets
the Instagram camera. Each card is found by a flood fill from a point on it, so only that
card's pixels change. Coordinates are for ui/static/icons/icon-512x512.png.
"""

import colorsys
from collections import deque
from PIL import Image, ImageDraw

K = 16  # supersampling for the glyphs

def flood(px, seed, t, box):
    l, tp, r, b = box
    seen = {seed}; q = deque([seed])
    while q:
        x, y = q.popleft(); c = px[x, y]
        for n in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
            if n in seen or not (l <= n[0] < r and tp <= n[1] < b): continue
            v = px[n]
            if v[3] > 200 and max(abs(v[i] - c[i]) for i in range(3)) <= t:
                seen.add(n); q.append(n)
    return seen

def glyph_triangle(px, seed, box):
    """The play triangle on a card: the white region around seed, and the light 1 px edge around it."""
    core = flood(px, seed, 30, box)
    edge = {(x + dx, y + dy) for x, y in core for dx in range(-2, 3) for dy in range(-2, 3)}
    return core | {q for q in edge if box[0] <= q[0] < box[2] and box[1] <= q[1] < box[3] and colorsys.rgb_to_hsv(*(ch / 255 for ch in px[q][:3]))[2] > 0.6}

def dilate(points, n):
    for _ in range(n):
        points = points | {(x + dx, y + dy) for x, y in points for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1))}
    return points

def inpaint(px, card, hole):
    """Fill hole pixels by interpolating each row between the nearest card pixels left and right."""
    for x, y in sorted(hole, key=lambda p: (p[1], p[0])):
        lx = x - 1
        while (lx, y) in hole: lx -= 1
        rx = x + 1
        while (rx, y) in hole: rx += 1
        a, b = px[lx, y], px[rx, y]
        f = (x - lx) / (rx - lx)
        px[x, y] = tuple(round(a[i] + (b[i] - a[i]) * f) for i in range(3)) + (255,)

def tiktok_note(size, w):
    """The note as K-supersampled white strokes: stem, ring head, flag."""
    n = size * K
    m = Image.new("L", (n, n), 0); d = ImageDraw.Draw(m)
    sw = round(w * n)
    sx = 0.56 * n
    d.line((sx, 0.1 * n, sx, 0.68 * n), fill=255, width=sw)
    hr = 0.2 * n; hx, hy = sx - hr + sw / 2, 0.68 * n
    d.ellipse((hx - hr, hy - hr, hx + hr, hy + hr), outline=255, width=sw)
    fr = 0.24 * n
    d.arc((sx - sw / 2, 0.1 * n - fr, sx + 2 * fr, 0.1 * n + fr), 90, 180, fill=255, width=sw)
    return m

def tiktok(size):
    note = tiktok_note(size, 0.15)
    o = round(0.05 * size * K)
    out = Image.new("RGBA", note.size, (0, 0, 0, 0))
    for colour, dx in (((37, 244, 238), -o), ((254, 44, 85), o)):
        layer = Image.new("RGBA", note.size, colour + (255,))
        shifted = Image.new("L", note.size, 0); shifted.paste(note, (dx, dx))
        out.paste(layer, (0, 0), shifted)
    out.paste(Image.new("RGBA", note.size, (255, 255, 255, 255)), (0, 0), note)
    return out

def instagram(size):
    n = size * K
    m = Image.new("L", (n, n), 0); d = ImageDraw.Draw(m)
    sw = round(0.1 * n); p = 0.08 * n
    d.rounded_rectangle((p, p, n - p, n - p), radius=0.27 * n, outline=255, width=sw)
    r = 0.2 * n; c = n / 2
    d.ellipse((c - r, c - r, c + r, c + r), outline=255, width=sw)
    dr = 0.06 * n; dx, dy = 0.72 * n, 0.28 * n
    d.ellipse((dx - dr, dy - dr, dx + dr, dy + dr), fill=255)
    out = Image.new("RGBA", m.size, (255, 255, 255, 0)); out.putalpha(m)
    return out

def place(img, glyph, centre, size, degrees, clip):
    """Rotate the supersampled glyph, scale it to size px and composite it at centre, only inside clip."""
    g = glyph.rotate(-degrees, resample=Image.Resampling.BICUBIC, expand=True)
    px_size = round(g.width / K)
    g = g.resize((px_size, px_size), Image.Resampling.LANCZOS)
    x0, y0 = round(centre[0] - px_size / 2), round(centre[1] - px_size / 2)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0)); layer.paste(g, (x0, y0))
    la = layer.getchannel("A"); lp = la.load()
    for y in range(img.height):
        for x in range(img.width):
            if lp[x, y] and (x, y) not in clip: lp[x, y] = 0
    layer.putalpha(la)
    img.alpha_composite(layer)

def compose(img):
    """img: the 512 px PWA art, RGBA. Returns a copy with the three platform cards."""
    img = img.copy(); px = img.load()
    box = (300, 50, 460, 170)
    # Back card (pink) -> TikTok: black, its play triangle removed, then the note.
    tk = flood(px, (385, 80), 14, box)
    ig = flood(px, (425, 135), 14, box)
    red = flood(px, (330, 115), 14, (260, 50, 460, 170))
    keep_out = dilate(ig, 3) | dilate(red, 3)
    tk_tri = glyph_triangle(px, (366, 86), (358, 74, 381, 99))
    ig_tri = glyph_triangle(px, (398, 126), (388, 111, 415, 142))
    inpaint(px, tk, tk_tri)
    inpaint(px, ig, ig_tri)
    # The card, its rim, and its shadowed lower strip between the red and Instagram cards.
    grow = tk | tk_tri
    for _ in range(30):
        grow |= {q for q in dilate(grow, 1) - grow
                 if 330 <= q[0] < 400 and 55 <= q[1] < 128 and q not in keep_out and px[q][3] > 0
                 and colorsys.rgb_to_hsv(*(ch / 255 for ch in px[q][:3]))[0] > 0.8}
    for p in grow:
        r, g, b, a = px[p]
        lum = 0.3 * r + 0.59 * g + 0.11 * b
        v = round(min(255, 14 + max(0, lum - 95) * 0.55))
        px[p] = (v, v, v + 2, a)
    place(img, tiktok(26), (369, 86), 26, 10, grow)
    place(img, instagram(24), (401, 126), 24, 12, ig | ig_tri)
    return img

