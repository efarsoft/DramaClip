"""群二维码换码：从微信群码弹窗截图里裁出二维码本体，导出 README 与关于页两份资产。

微信群「群聊二维码」弹窗每次高度不同，二维码的纵向位置会漂，不能写死坐标。做法是拿
灰度二值化后的行投影找二维码那一段（每行黑色像素占比 > 15%，是图里唯一的宽连续块），
再在这一段里取黑色像素的 x 范围，按较长边加一圈白边裁成方图。

用法（Windows 下须用 service 的 venv 跑，依赖 Pillow + numpy）：

    .\\.venv\\Scripts\\python.exe ..\\tools\\crop_wechat_group.py "C:\\path\\to\\截图.png"

会覆盖 docs/images/wechat-group.png（256 方图）与 desktop/src/assets/images/wechat-group.jpg
（268 方图），旧图先备份到 service/scratch/qr_backup/。两处尺寸沿用历史资产，页面里的
width/height 不用跟着改。
"""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
PNG_OUT = ROOT / "docs" / "images" / "wechat-group.png"
JPG_OUT = ROOT / "desktop" / "src" / "assets" / "images" / "wechat-group.jpg"
BACKUP = ROOT / "service" / "scratch" / "qr_backup"

_ROW_SHARE = 0.15  # 二维码每行黑像素占比（实测约 40%，取 15% 已能排除文字行）
_MAX_GAP = 12  # 白模块会把行投影打成碎片，间隙小于此值视为同一段


def _qr_band(black: np.ndarray) -> tuple[int, int]:
    """行投影里找二维码所在的纵向区间（最长的宽连续段）。"""
    rows = black.sum(axis=1)
    heavy = rows > black.shape[1] * _ROW_SHARE
    spans: list[list[int]] = []
    start = None
    for i, hit in enumerate(heavy):
        if hit and start is None:
            start = i
        elif not hit and start is not None:
            if spans and start - spans[-1][1] <= _MAX_GAP:
                spans[-1][1] = i - 1
            else:
                spans.append([start, i - 1])
            start = None
    if start is not None:
        spans.append([start, len(heavy) - 1])
    if not spans:
        raise SystemExit("图里没找到二维码：行投影没有宽连续段，换一张没裁过的弹窗截图")
    return tuple(max(spans, key=lambda s: s[1] - s[0]))


def crop_qr(src: Path, pad: float) -> Image.Image:
    img = Image.open(src).convert("RGB")
    gray = np.array(img.convert("L"))
    y0, y1 = _qr_band(gray < 100)
    band = gray[y0 : y1 + 1] < 100
    ys, xs = np.where(band)
    left, right = int(xs.min()), int(xs.max())
    top, bottom = int(ys.min()) + y0, int(ys.max()) + y0
    side = max(right - left + 1, bottom - top + 1)
    half = side / 2 + round(side * pad)
    cx, cy = (left + right) / 2, (top + bottom) / 2
    box = (round(cx - half), round(cy - half), round(cx + half), round(cy + half))
    return img.crop(box)


def main() -> None:
    parser = argparse.ArgumentParser(description="裁剪群二维码并覆盖两处资产")
    parser.add_argument("src", type=Path, help="微信群码弹窗截图")
    parser.add_argument("--pad", type=float, default=0.06, help="二维码本体外的留白比例")
    parser.add_argument("--png-size", type=int, default=256)
    parser.add_argument("--jpg-size", type=int, default=268)
    args = parser.parse_args()

    crop = crop_qr(args.src, args.pad)
    BACKUP.mkdir(parents=True, exist_ok=True)
    for out in (PNG_OUT, JPG_OUT):
        old = BACKUP / f"old_{out.name}"
        if out.exists() and not old.exists():
            shutil.copy2(out, old)
    crop.resize((args.png_size, args.png_size), Image.LANCZOS).save(PNG_OUT, "PNG", optimize=True)
    crop.resize((args.jpg_size, args.jpg_size), Image.LANCZOS).save(
        JPG_OUT, "JPEG", quality=92, subsampling=0
    )
    print(f"crop {crop.size} -> {PNG_OUT.name} {args.png_size} / {JPG_OUT.name} {args.jpg_size}")


if __name__ == "__main__":
    main()
