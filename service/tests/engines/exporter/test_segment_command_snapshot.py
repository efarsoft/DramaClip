"""单段命令快照：拆模块前后必须逐字节一致。

命令是 ffmpeg 的 ABI，注释里每个参数都有实测理由；拆文件只许搬代码，不许顺手
改参数。案例覆盖两条音频分支、语义擦除、ASS/标注叠加与硬编+jitter。

随包字体目录是随检出位置变的绝对路径（本机盘符、CI 的 runner 工作目录各不相同），
哈希前换成占位符——2026-12-08 实锤：原冻结值只在仓库位于 `D:\\PersonProjects\\DramaClip`
时成立，CI 上同一份代码算出另一个哈希。
"""

from __future__ import annotations

import hashlib
import json
import random

import pytest

from dramaclip.engines.exporter import encoder
from dramaclip.infra import compute_budget
from dramaclip.infra.paths import resolve_resources_dir

#: 与 `caption_font.fontsdir_option` 同一口径：正斜杠、盘符冒号转义
_FONTS_DIR = (resolve_resources_dir() / "fonts").as_posix().replace(":", "\\:")
_FONTS_DIR_PLACEHOLDER = "<resources>/fonts"

_CASES = {
    "original": {"audio": "original", "tts_audio": None},
    "narration": {"audio": "narration", "tts_audio": "tts.mp3"},
    "ducked_fade": {"audio": "ducked", "tts_audio": "tts.mp3", "transition": "fade"},
    "erase": {
        "audio": "original",
        "tts_audio": None,
        "erase_rects": [(0.8, 0.9)],
        "erase_windows": [(1.0, 2.0)],
    },
    "ass_label": {
        "audio": "original",
        "tts_audio": None,
        "ass_path": "C:/data/seg.ass",
        "ai_label_vf": "drawtext=x",
        "drama_name_vf": "drawtext=y",
    },
    "hw_jitter": {
        "audio": "narration",
        "tts_audio": "tts.mp3",
        "video_codec": "h264_nvenc",
        "fps": 25.0,
        "jitter_enabled": True,
    },
}

_HASHES = {
    # 软编段命令加 `-threads <cpu//parallel>`（线程预算按核数均分）：libx264 五条变了，
    # hw_jitter 走 h264_nvenc 不吃 -threads，未变。
    # 接缝淡入淡出收进原声床后，三个混音案例的滤镜串变化，original 直通分支不变。
    "original": "8268d842a543193ff0a46d4e86e33dddcfe5f825bc33147f9a9d5a3995a96707",
    "narration": "ddf3c23583c9eb90649b29c2d008276c9f96178d959c1434157d780ee400ebcf",
    "ducked_fade": "4ce13701ae2f004f4bd861487803907009ad448ccd6625247d74d91ff8e3a864",
    "erase": "dbb53db8c45e44242be93f6b5a1cde3fb38a342e984bf14d9e53f500f5648411",
    "ass_label": "32b228a4a3e74915d811f80dba538ff82f1963b5f9e3ef93e766766642196132",
    "hw_jitter": "a478bdbaef1619fd538879a82ee9f7ca5a6c01d051b2c05f3be065303e1e7599",
}


@pytest.mark.parametrize("name", sorted(_CASES))
def test_command_snapshot(name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # 软编 -threads 按本机核数算：钉 16 核，快照哈希才不随构建机变形。
    monkeypatch.setattr(compute_budget, "cpu_count", lambda: 16)
    args = encoder.cut_segment_args(
        "src.mp4", "out.mp4", start=1.0, end=5.5, rng=random.Random(0), **_CASES[name]
    )
    normalized = [
        arg.replace(_FONTS_DIR, _FONTS_DIR_PLACEHOLDER) if isinstance(arg, str) else arg
        for arg in args
    ]
    raw = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode()
    assert hashlib.sha256(raw).hexdigest() == _HASHES[name]
