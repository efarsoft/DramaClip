"""公众号封面生成：底图 + 左侧压字，输出 2.35:1 与 1:1 两个尺寸。

用法：
    cd service
    .\\.venv\\Scripts\\python.exe ..\\tools\\make_cover.py ^
        --bg ..\\service\\scratch\\cover_bg.png ^
        --title "今晚，|能不能交片" ^
        --sub "素材不敢上传，断点不敢关电脑" ^
        --out ..\\docs\\images\\cover\\01-加班.png

标题用 | 分行。输出会同时生成 <out> 与 <out 同名>-square.png。
"""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_BOLD = "C:/Windows/Fonts/msyhbd.ttc"
FONT_REG = "C:/Windows/Fonts/msyh.ttc"

WIDE = (1200, 510)
SQUARE = (900, 900)


def _load(path: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(path, size)


def _scrim(img: Image.Image, side: str = "left", strength: int = 215) -> Image.Image:
    """压暗一侧，保证文字可读。"""
    w, h = img.size
    mask = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask)
    span = int(w * 0.82)
    for x in range(span):
        ratio = x / span
        alpha = int(strength * (1 - ratio) ** 1.5)
        draw.line([(x, 0), (x, h)], fill=alpha)
    black = Image.new("RGB", (w, h), (6, 10, 16))
    return Image.composite(black, img, mask)


def _cover(bg: Image.Image, size: tuple[int, int], title: str, sub: str, brand: str) -> Image.Image:
    tw, th = size
    # 铺满
    scale = max(tw / bg.width, th / bg.height)
    img = bg.resize((int(bg.width * scale) + 1, int(bg.height * scale) + 1), Image.LANCZOS)
    left = (img.width - tw) // 2
    top = (img.height - th) // 2
    img = img.crop((left, top, left + tw, top + th)).convert("RGB")
    img = _scrim(img)

    draw = ImageDraw.Draw(img)
    pad = int(tw * 0.058)

    big = int(tw * 0.072) if tw > 800 else int(tw * 0.088)
    small = max(16, int(tw * 0.020))
    f_big = _load(FONT_BOLD, big)
    f_small = _load(FONT_REG, small)
    f_brand = _load(FONT_BOLD, max(15, int(tw * 0.017)))

    lines = [x for x in title.split("|") if x.strip()]
    line_h = int(big * 1.28)
    block_h = line_h * len(lines)
    y = (th - block_h) // 2 + int(th * 0.015)

    # 标题上方的细线
    draw.line([(pad, y - int(th * 0.075)), (pad + int(tw * 0.075), y - int(th * 0.075))],
              fill=(94, 214, 192), width=max(2, tw // 400))

    for line in lines:
        draw.text((pad, y), line, font=f_big, fill=(242, 246, 250))
        y += line_h

    if sub:
        draw.text((pad, y + int(th * 0.03)), sub, font=f_small, fill=(158, 176, 194),
                  stroke_width=3, stroke_fill=(8, 12, 18))

    if brand:
        bw = draw.textlength(brand, font=f_brand)
        draw.text((tw - pad - bw, th - pad - int(th * 0.028)), brand,
                  font=f_brand, fill=(128, 144, 160), stroke_width=2, stroke_fill=(8, 12, 18))
    return img


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bg", required=True)
    ap.add_argument("--title", required=True)
    ap.add_argument("--sub", default="")
    ap.add_argument("--brand", default="DramaClip")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    bg = Image.open(args.bg).convert("RGB")
    bg = bg.filter(ImageFilter.GaussianBlur(0.4))

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    wide = _cover(bg, WIDE, args.title, args.sub, args.brand)
    wide.save(out, quality=92)
    sq = _cover(bg, SQUARE, args.title, args.sub, args.brand)
    sq.save(out.with_name(out.stem + "-square" + out.suffix), quality=92)
    print(f"ok: {out} ({wide.width}x{wide.height})")
    print(f"ok: {out.with_name(out.stem + '-square' + out.suffix)} ({sq.width}x{sq.height})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())