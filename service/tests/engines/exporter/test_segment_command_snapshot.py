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
    "original": "f9fcc1c995396a3efedec94db6781e1e80870a04683ebee0d5b716ae5075ca45",
    "narration": "f4b0b9310ed7debdc7115a4e2f1d39bd12189fa34d8f6fac1cece6205e100518",
    "ducked_fade": "f47d1a42dd0bed7af4a0dc0d4b94268007b7559706600b2e4d269feb31881c6a",
    "erase": "19dc8041bff3b4ef3246f32017ca9b4b1699b29d492e7db8434f510431042016",
    "ass_label": "7803977835dfefea632b31e6ed61e3eac05e2ee33ffdd558f5b19a8b6e8c5a40",
    "hw_jitter": "e06140e88a6c20cc26db9f9fb204ac495c383629224efa0f464b8a5011c8b2fd",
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
