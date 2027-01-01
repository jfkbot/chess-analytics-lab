"""Regenerate the docs social card with `python scripts/build_social_preview.py` (Pillow)."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FONT = ROOT / "src/chess_analytics/dashboard/static/fonts/inter-latin-wght-normal.woff2"
FOOTER = "jfkbot / github.com/jfkbot/chess-analytics-lab"


def main() -> None:
    from PIL import Image, ImageDraw, ImageFont

    teal = "#116559"
    heading = "#203433"
    muted = "#586C69"
    image = Image.new("RGB", (1200, 630), "#FAF9F5")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 1199, 16), fill=teal)
    draw.rectangle((72, 508, 1128, 509), fill="#D7DED7")

    def text(x: int, baseline: int, label: str, size: int, color: str, weight: int = 400) -> None:
        font = ImageFont.truetype(FONT, size)
        font.set_variation_by_axes([weight])
        draw.text((x, baseline), label, font=font, fill=color, anchor="ls")

    text(71, 98, "DATA / ANALYTICS / EVALUATED AI", 23, teal, 750)
    text(68, 225, "Chess Analytics", 74, heading, 700)
    text(68, 310, "Lab", 74, heading, 700)
    text(71, 394, "Reliable data. Inspectable results.", 31, muted)
    text(72, 435, "A reproducible Python + DuckDB portfolio project.", 24, muted)
    text(72, 564, FOOTER, 21, teal)
    image.save(ROOT / "site/assets/social-preview.png", optimize=True)


if __name__ == "__main__":
    main()
