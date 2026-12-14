"""Draws the Claude Creative Studio mark and writes the app's logo and Android launcher icons.

Run with: python3 tool/make_logo.py   (needs Pillow). The mark is original: a lens ring holding a play
triangle, with a short three-clip timeline under it, on a deep-plum to coral gradient.
"""
from __future__ import annotations

import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
RES = ROOT / "android" / "app" / "src" / "main" / "res"
S = 4  # supersampling

PLUM, CORAL, GOLD = (38, 24, 74), (233, 112, 86), (255, 196, 120)


def gradient(size: int) -> Image.Image:
    img = Image.new("RGB", (size, size))
    px = img.load()
    for y in range(size):
        for x in range(size):
            t = min(1.0, max(0.0, (0.35 * x + 0.65 * y) / size))
            t = t * t * (3 - 2 * t)
            px[x, y] = tuple(int(PLUM[i] + (CORAL[i] - PLUM[i]) * t) for i in range(3))
    return img


def mark(size: int, color=(255, 255, 255), scale: float = 1.0) -> Image.Image:
    """The white mark on transparency, centred, filling `scale` of the canvas."""
    n = size * S
    im = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    c = n / 2
    u = n * scale / 100.0  # 1 unit = 1% of the mark box
    cy = c - 6 * u
    # Lens ring with a gap at the top right (a "shutter" opening).
    r, w = 30 * u, 6.5 * u
    d.arc([c - r, cy - r, c + r, cy + r], start=-35, end=275, fill=color + (255,), width=int(w))
    # Spark dot in the gap.
    a = math.radians(-62)
    sx, sy, sr = c + r * math.cos(a), cy + r * math.sin(a), 5 * u
    d.ellipse([sx - sr, sy - sr, sx + sr, sy + sr], fill=GOLD + (255,))
    # Play triangle, optically centred.
    t = 15 * u
    d.polygon([(c - 0.75 * t + 2 * u, cy - t), (c - 0.75 * t + 2 * u, cy + t), (c + 1.05 * t + 2 * u, cy)],
              fill=color + (255,))
    # Timeline: three clips of different lengths.
    y0, h, gap = cy + r + 11 * u, 6 * u, 3.5 * u
    widths = [20 * u, 13 * u, 9 * u]
    x = c - (sum(widths) + 2 * gap) / 2
    for i, wd in enumerate(widths):
        fill = (GOLD if i == 1 else color) + (255,)
        d.rounded_rectangle([x, y0, x + wd, y0 + h], radius=h / 2, fill=fill)
        x += wd + gap
    return im.resize((size, size), Image.LANCZOS)


def rounded(img: Image.Image, radius_frac: float) -> Image.Image:
    n = img.size[0]
    m = Image.new("L", (n * S, n * S), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, n * S - 1, n * S - 1], radius=int(n * S * radius_frac), fill=255)
    out = img.convert("RGBA")
    out.putalpha(m.resize((n, n), Image.LANCZOS))
    return out


def full_icon(size: int, radius_frac: float = 0.22, scale: float = 0.78) -> Image.Image:
    bg = gradient(size).convert("RGBA")
    shadow = mark(size, (0, 0, 0), scale).filter(ImageFilter.GaussianBlur(size / 90))
    shadow.putalpha(shadow.getchannel("A").point(lambda v: v * 0.25))
    bg.alpha_composite(shadow, (0, int(size * 0.012)))
    bg.alpha_composite(mark(size, scale=scale))
    return rounded(bg, radius_frac) if radius_frac else bg


def main() -> None:
    full_icon(1024).save(ROOT / "assets" / "branding" / "logo.png")
    legacy = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}
    for dpi, px in legacy.items():
        full_icon(px, 0.2).save(RES / f"mipmap-{dpi}" / "ic_launcher.png")
        full_icon(px, 0.5).save(RES / f"mipmap-{dpi}" / "ic_launcher_round.png")
        a = int(px * 108 / 48)
        # Adaptive icon layers: the mark stays inside the 66/108 safe zone.
        mark(a, scale=0.56).save(RES / f"mipmap-{dpi}" / "ic_launcher_foreground.png")
        gradient(a).save(RES / f"mipmap-{dpi}" / "ic_launcher_background.png")
    anydpi = RES / "mipmap-anydpi-v26"
    anydpi.mkdir(exist_ok=True)
    xml = ('<?xml version="1.0" encoding="utf-8"?>\n'
           '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">\n'
           '    <background android:drawable="@mipmap/ic_launcher_background"/>\n'
           '    <foreground android:drawable="@mipmap/ic_launcher_foreground"/>\n'
           '    <monochrome android:drawable="@mipmap/ic_launcher_foreground"/>\n'
           '</adaptive-icon>\n')
    (anydpi / "ic_launcher.xml").write_text(xml)
    (anydpi / "ic_launcher_round.xml").write_text(xml)


if __name__ == "__main__":
    main()
