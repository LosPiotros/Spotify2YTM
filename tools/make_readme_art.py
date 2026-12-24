"""Compose the README images from the demo screenshots (run tools/demo_screenshots.py first).

  .venv\\Scripts\\python tools\\make_readme_art.py      (needs: pip install pillow; Windows fonts)

Writes docs/screenshots/hero.png and docs/screenshots/languages.png.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "docs" / "screenshots"
FONTS = Path("C:/Windows/Fonts")
BG, SURF, TEXT, MUTED, AMBER = "#1E1726", "#2A2133", "#F3EDE4", "#A99BB8", "#F2B544"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    f = ImageFont.truetype(str(FONTS / "bahnschrift.ttf"), size)
    try:
        f.set_variation_by_name("Bold" if bold else "Regular")
    except OSError, ValueError:
        pass
    return f


def rounded(img: Image.Image, radius: int) -> Image.Image:
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, *img.size), radius, fill=255)
    out = img.convert("RGBA")
    out.putalpha(mask)
    return out


def paste_card(canvas: Image.Image, shot: Image.Image, xy: tuple[int, int], width: int, radius: int = 18) -> None:
    h = round(shot.height * width / shot.width)
    card = rounded(shot.resize((width, h), Image.Resampling.LANCZOS), radius)
    shadow = Image.new("RGBA", (width + 120, h + 120), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((60, 70, 60 + width, 70 + h), radius, fill=(0, 0, 0, 150))
    shadow = shadow.filter(ImageFilter.GaussianBlur(28))
    canvas.alpha_composite(shadow, (xy[0] - 60, xy[1] - 60))
    border = Image.new("RGBA", (width + 2, h + 2), (0, 0, 0, 0))
    ImageDraw.Draw(border).rounded_rectangle((0, 0, width + 1, h + 1), radius + 1, outline=(255, 255, 255, 40), width=1)
    canvas.alpha_composite(card, xy)
    canvas.alpha_composite(border, (xy[0] - 1, xy[1] - 1))


def glow(size: tuple[int, int], center: tuple[int, int], radius: int, color=(242, 181, 68), alpha=70) -> Image.Image:
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    x, y = center
    ImageDraw.Draw(layer).ellipse((x - radius, y - radius, x + radius, y + radius), fill=(*color, alpha))
    return layer.filter(ImageFilter.GaussianBlur(radius // 2))


def hero() -> None:
    W, H = 1600, 760
    c = Image.new("RGBA", (W, H), BG)
    c.alpha_composite(glow((W, H), (1180, 380), 420, alpha=45))
    c.alpha_composite(glow((W, H), (160, 700), 300, color=(140, 90, 200), alpha=40))
    d = ImageDraw.Draw(c)
    d.text((80, 150), "Spotify", font=font(76, True), fill=TEXT)
    arrow = ImageFont.truetype(str(FONTS / "segoeuib.ttf"), 70)  # Bahnschrift has no arrow glyph
    d.text((80, 236), "→", font=arrow, fill=AMBER)
    d.text((80 + int(d.textlength("→ ", font=arrow)), 240), "YouTube Music", font=font(76, True), fill=TEXT)
    d.text((84, 350), "Move your whole library — carefully.", font=font(32), fill=MUTED)
    y = 430
    for line in (
        "Official versions, no covers or sped-up edits",
        "Same order, no duplicates, resumable",
        "Free, local, 6 languages",
    ):
        d.ellipse((86, y + 11, 98, y + 23), fill=AMBER)
        d.text((114, y), line, font=font(26), fill=TEXT)
        y += 48
    paste_card(c, Image.open(SHOTS / "en-2-choose.png"), (760, 70), 640)
    paste_card(c, Image.open(SHOTS / "en-4-done.png"), (900, 300), 640)
    c.convert("RGB").save(SHOTS / "hero.png", optimize=True)


def languages() -> None:
    langs = [
        ("pl", "Polski"),
        ("en", "English"),
        ("de", "Deutsch"),
        ("es", "Español"),
        ("fr", "Français"),
        ("uk", "Українська"),
    ]
    tw, gap, pad = 520, 36, 50
    th = round(900 * tw / 1350)
    W = pad * 2 + tw * 3 + gap * 2
    H = pad * 2 + (th + 56) * 2 + gap
    c = Image.new("RGBA", (W, H), BG)
    d = ImageDraw.Draw(c)
    for i, (code, name) in enumerate(langs):
        x = pad + (i % 3) * (tw + gap)
        y = pad + (i // 3) * (th + 56 + gap)
        d.text((x + 4, y), name, font=font(28, True), fill=AMBER)
        paste_card(c, Image.open(SHOTS / f"{code}-3-transfer.png"), (x, y + 50), tw, 12)
    c.convert("RGB").save(SHOTS / "languages.png", optimize=True)


if __name__ == "__main__":
    hero()
    languages()
    print("hero.png, languages.png")
