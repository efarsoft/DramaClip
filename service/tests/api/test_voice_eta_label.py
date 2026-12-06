"""导出进度的配音文案：段数必报，剩余时长只在估算够格时附上。"""

from __future__ import annotations

from dramaclip.api.voice_prep import _voice_label


def test_label_without_eta_keeps_segment_counts() -> None:
    assert _voice_label(1, 3, None) == "配音合成 1/3 段"
    assert _voice_label(3, 3, 0.0) == "配音合成 3/3 段"


def test_label_carries_eta_when_available() -> None:
    assert _voice_label(2, 6, 600.0) == "配音合成 2/6 段 · 约剩 10 分钟"
    assert _voice_label(2, 6, 43.0) == "配音合成 2/6 段 · 约剩 40 秒"
