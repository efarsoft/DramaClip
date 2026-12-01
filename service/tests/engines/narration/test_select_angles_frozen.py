"""冻结角度回放（评测协议）：select_angles 挂 _frozen_briefs_json 时零 LLM。

第四批判据硬化（同角度严格 A/B）的地基：跨版本复用同一组角度，
严格对照只剩「提示词版本」一个变量。
"""

from __future__ import annotations

from typing import Any

import pytest

from dramaclip.engines.narration import angles
from dramaclip.engines.narration.models import StorySpine

_SPINE: dict[str, Any] = {
    "protagonist": "沈枝枝",
    "goal": "拿回被吞的嫁妆",
    "counterpart": "吞产的二叔",
    "transaction": "嫁妆房契",
    "turn": "公堂上二叔亮出了真正的房契",
    "resolution": "公堂对质",
    "suspense": "二叔背后的靠山还没露面",
    "cliffhanger": "靠山的名帖从袖中滑出",
    "core_motif": "烧了一半的婚书",
}


def _brief(name: str) -> dict[str, Any]:
    return {
        "name": name,
        "reason": "冲突最密的一段",
        "hook": "她把婚书扔进了火里",
        "arc": "复仇线",
        "spine": dict(_SPINE),
        "episode_numbers": [1, 2],
    }


def _reject_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    """冻结回放绝不许走 LLM：client 构造即失败。"""

    def _boom(*_a: Any, **_k: Any) -> None:
        raise AssertionError("冻结回放触发了 LLM 调用")

    monkeypatch.setattr(angles, "client_for", _boom)


def test_frozen_briefs_replay_without_llm(monkeypatch: pytest.MonkeyPatch) -> None:
    """挂 _frozen_briefs_json：按 mode 取冻结 briefs，零 LLM，多余条目裁到 k。"""
    import json

    _reject_llm(monkeypatch)
    settings = {
        "_frozen_briefs_json": json.dumps(
            {
                "full_narration": [_brief("堵门红包"), _brief("钻戒协议"), _brief("黑卡抢婚")],
                "cross_narration": [_brief("交叉线")],
            }
        )
    }
    episode_inputs = [{"number": 1, "duration": 12.0, "segments": []}]

    out = angles.select_angles(
        "full_narration",
        mode_label="全片解说",
        k=2,
        episode_inputs=episode_inputs,
        settings=settings,
        excluded=[],
    )
    assert [brief.name for brief in out] == ["堵门红包", "钻戒协议"]
    assert out[0].spine is not None
    assert isinstance(out[0].spine, StorySpine)
    assert out[0].spine.goal == "拿回被吞的嫁妆"


def test_frozen_briefs_short_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """冻结集不足 k：如实报缺，不回落 LLM 凑数（混用即破坏严格对照）。"""
    import json

    _reject_llm(monkeypatch)
    settings = {"_frozen_briefs_json": json.dumps({"full_narration": [_brief("只有一条")]})}
    with pytest.raises(ValueError, match="冻结角度不足"):
        angles.select_angles(
            "full_narration",
            mode_label="全片解说",
            k=2,
            episode_inputs=[{"number": 1, "duration": 12.0, "segments": []}],
            settings=settings,
            excluded=[],
        )


def test_no_frozen_key_keeps_llm_path(monkeypatch: pytest.MonkeyPatch) -> None:
    """不挂冻结键：原 LLM 路径照常（client 正常构造，返回空转写按既有语义报错）。"""
    settings: dict[str, str] = {}

    class _Client:
        def chat_json(self, *_a: Any, **_k: Any) -> dict[str, Any]:
            return {"angles": []}

    monkeypatch.setattr(angles, "client_for", lambda *_a, **_k: _Client())
    with pytest.raises(ValueError):
        angles.select_angles(
            "full_narration",
            mode_label="全片解说",
            k=1,
            episode_inputs=[{"number": 1, "duration": 12.0, "segments": []}],
            settings=settings,
            excluded=[],
        )
