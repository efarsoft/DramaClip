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
    # 2026-12-09 侧链补静音（`[sc0]apad=whole_dur=…`）：旁白比画面短时 sidechaincompress
    # 按侧链收尾，会把压底后的原声一起截断，成片尾巴没声音（真机 160.3s 片子音轨只到
    # 157.76s）。三条带 TTS 的案例哈希随之更新，另三条（original/erase/ass_label）不变。
    "narration": "70b37f7e6f365fae52cd907a978401907f73fd393c58450587210373cfed1616",
    "ducked_fade": "4a3572547e1090c3f93625b79c331eed4523c0ea9cece6a1d3f333afa604a7a0",
    "erase": "19dc8041bff3b4ef3246f32017ca9b4b1699b29d492e7db8434f510431042016",
    "ass_label": "7803977835dfefea632b31e6ed61e3eac05e2ee33ffdd558f5b19a8b6e8c5a40",
    "hw_jitter": "db0a1ad23abf5de03c240965311b1149b01df54ab95ec54806f442fb8aeef9d4",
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
