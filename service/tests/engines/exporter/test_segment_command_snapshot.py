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
    # 声音淡入淡出改等功率曲线（afade 挂 curve=qsin）：六条案例的 afade 串都变了
    # （每条都带 0.10s 的 cut 级音频淡），画面 fade 串未动。
    "original": "45058308d082eed0134589b01d181967d00f195f2dfcf8ecfa65c583cecb24b3",
    "narration": "6606e63cfdae4c8fd0c634fc6eacf40101a3c06594bcab492820166305fe72c9",
    "ducked_fade": "3a45ad5fe50cc7dd9abfe974bb83974d7c3a5d726f9eac6d5304a8d1f13e7ba6",
    "erase": "0e60fa3f441794e679959c1b8ecf165e2a1f7b809da4cb072924441871183a58",
    "ass_label": "4faea01887bdfdefb2b56c0df5d1fa8a9ac7dba40ee8052499da493354941df1",
    "hw_jitter": "2125adb78930d2ae5365ba39a5bf6c1dbd992ebe0125b2029141b48682a7ae9a",
}


@pytest.mark.parametrize("name", sorted(_CASES))
def test_command_snapshot(name: str) -> None:
    args = encoder.cut_segment_args(
        "src.mp4", "out.mp4", start=1.0, end=5.5, rng=random.Random(0), **_CASES[name]
    )
    normalized = [
        arg.replace(_FONTS_DIR, _FONTS_DIR_PLACEHOLDER) if isinstance(arg, str) else arg
        for arg in args
    ]
    raw = json.dumps(normalized, ensure_ascii=False, separators=(",", ":")).encode()
    assert hashlib.sha256(raw).hexdigest() == _HASHES[name]
