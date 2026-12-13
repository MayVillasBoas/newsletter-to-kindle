"""Draw one standard cover for every issue, sized for Kindle screens and thumbnails.

Every current Kindle has a 3:4 screen, so the cover is 3:4. On a library
thumbnail about 4 cm wide, the smallest text here is still readable.
The font ships with the project: a missing system font can never shrink the text.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

FONT_FILE = Path(__file__).resolve().parent / "fonts" / "Literata.ttf"

WIDTH, HEIGHT = 1860, 2480
MARGIN = 130
BAND_HEIGHT = 860

# (largest, smallest) font size in pixels on the 1860 px wide cover
NAME_SIZES = (300, 170)
TITLE_SIZES = (230, 140)
META_SIZE = 104

BLACK = (0, 0, 0)
WHITE = (255, 255, 255)


def load_font(size: int, weight: int) -> ImageFont.FreeTypeFont:
    if not FONT_FILE.exists():
        raise FileNotFoundError(f"Cover font not found: {FONT_FILE}")
    font = ImageFont.truetype(str(FONT_FILE), size=size)
    font.set_variation_by_axes([72, weight])  # optical size, weight
    return font


def wrap(text: str, font: ImageFont.FreeTypeFont, max_width: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for word in text.split():
        trial = f"{current} {word}".strip()
        if not current or font.getlength(trial) <= max_width:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines


def fit(text: str, sizes: tuple[int, int], weight: int, max_width: int,
        max_height: int, leading: float) -> tuple[list[str], ImageFont.FreeTypeFont, int]:
    """Use the largest size that fits. At the smallest size, cut with an ellipsis."""
    largest, smallest = sizes
    for size in range(largest, smallest - 1, -6):
        font = load_font(size, weight)
        step = round(size * leading)
        lines = wrap(text, font, max_width)
        if len(lines) * step <= max_height and all(font.getlength(x) <= max_width for x in lines):
            return lines, font, step
    font = load_font(smallest, weight)
    step = round(smallest * leading)
    room = max(1, max_height // step)
    lines = wrap(text, font, max_width)
    if len(lines) > room:
        words = " ".join(lines[:room]).split()
        while words:
            trial = wrap(" ".join(words).rstrip(" ,;:.–—-") + "…", font, max_width)
            if len(trial) <= room:
                lines = trial
                break
            words.pop()
    return lines, font, step


def draw_cover(path: Path, newsletter: str, title: str, author: str = "", details: str = "") -> Path:
    im = Image.new("RGB", (WIDTH, HEIGHT), WHITE)
    draw = ImageDraw.Draw(im)
    inner = WIDTH - 2 * MARGIN

    # Band: which newsletter this is
    draw.rectangle((0, 0, WIDTH, BAND_HEIGHT), fill=BLACK)
    lines, font, step = fit(newsletter or title, NAME_SIZES, 700, inner, BAND_HEIGHT - 2 * MARGIN, 1.16)
    y = (BAND_HEIGHT - step * len(lines)) // 2
    for line in lines:
        draw.text((MARGIN, y + step // 2), line, font=font, fill=WHITE, anchor="lm")
        y += step

    # Footer: author, then date and reading time
    meta_lines = [x for x in (author, details) if x]
    meta_step = round(META_SIZE * 1.35)
    footer_top = HEIGHT - MARGIN - meta_step * len(meta_lines)
    if meta_lines:
        draw.rectangle((MARGIN, footer_top - 56, MARGIN + 300, footer_top - 46), fill=BLACK)
    y = footer_top
    for i, line in enumerate(meta_lines):
        meta_font = load_font(META_SIZE, 700 if i == 0 and author else 500)
        draw.text((MARGIN, y + meta_step // 2), line, font=meta_font, fill=BLACK, anchor="lm")
        y += meta_step

    # Title: what this issue is about
    if newsletter and title:
        top = BAND_HEIGHT + 110
        lines, font, step = fit(title, TITLE_SIZES, 600, inner, footer_top - 130 - top, 1.2)
        y = top
        for line in lines:
            draw.text((MARGIN, y + step // 2), line, font=font, fill=BLACK, anchor="lm")
            y += step

    # Outline: keeps the cover visible on a white library page
    draw.rectangle((0, 0, WIDTH - 1, HEIGHT - 1), outline=BLACK, width=8)
    im.save(path, format="JPEG", quality=92, optimize=True)
    return path
