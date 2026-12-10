"""A6 整段渲染快照：12 个固定输入，锁 system+user 的真实拼装结果。

与 `test_prompt_snapshots.py`（锁 10 条默认文本）互补：这里锁的是「题材注入、
风格指令、覆盖层、槽位块、转写块」拼完之后真正发给模型的那两段字符串。

更新方式（只在确认改动后执行，然后提交 fixture diff）：
    PROMPT_SNAPSHOT_UPDATE=1 pytest tests/engines/narration/test_prompt_rendered_snapshots.py
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

import pytest

from dramaclip.engines.analysis.models import AsrSegment
from dramaclip.engines.narration import copywriter, flow_prompt, scriptwriter
from dramaclip.engines.narration.casting import EpisodeMaterial
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.engines.narration.pipeline import MODE_LABELS

_FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "prompts" / "rendered"
_ANGLE = "角度：她当众撕婚书，顾家没有一个人敢拦。"
_PROJECT = "测试剧"

_EPISODES = [
    {
        "number": 1,
        "episode_id": "ep1",
        "duration": 12.0,
        "segments": [
            {"start": 0.0, "end": 3.0, "text": "你嫁进顾家三年，连一声妈都没叫过。"},
            {"start": 3.0, "end": 6.0, "text": "今天，她把离婚协议拍在桌上。"},
            {"start": 6.0, "end": 9.0, "text": "顾家上下，没有一个人敢出声。"},
            {"start": 9.0, "end": 12.0, "text": "他第一次低声下气求她。"},
        ],
    },
    {
        "number": 2,
        "episode_id": "ep2",
        "duration": 12.0,
        "segments": [
            {"start": 0.0, "end": 4.0, "text": "他以为她只是闹脾气。"},
            {"start": 4.0, "end": 8.0, "text": "直到审计报告摊开，顾氏挪用公款三亿。"},
            {"start": 8.0, "end": 12.0, "text": "签字的人，是他的母亲。"},
        ],
    },
    {
        "number": 3,
        "episode_id": "ep3",
        "duration": 12.0,
        "segments": [
            {"start": 0.0, "end": 5.0, "text": "警车停在门口，她站在雨里。"},
            {"start": 5.0, "end": 9.0, "text": "他第一次低声下气求她。"},
            {"start": 9.0, "end": 12.0, "text": "她只说了一句：晚了。"},
        ],
    },
]

_EP1_ASR = [AsrSegment.model_validate(seg) for seg in _EPISODES[0]["segments"]]


def _settings(genre: str, directives: str = "") -> dict[str, str]:
    return {
        "_project_name": _PROJECT,
        "_genre": genre,
        "_style_directives": directives,
    }


def _script(
    genre: str, directives: str = "", prompts: dict[str, str] | None = None
) -> tuple[str, str]:
    return scriptwriter.build_script_request(
        _EPISODES,
        project_name=_PROJECT,
        angle_block=_ANGLE,
        style_directives=directives,
        genre=genre,
        prompts=prompts,
    )


def _copy(mode: str, genre: str, directives: str = "") -> tuple[str, str]:
    plan = PlanData(
        mode=mode,
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=float(i * 4), end=float((i + 1) * 4),
                narration_id=f"n{i + 1}",
            )
            for i in range(3)
        ],
        narration_texts=[
            NarrationText(id=f"n{i + 1}", brief=brief)
            for i, brief in enumerate(["开场钩子", "冲突升级", "结尾导看"])
        ],
    )
    return copywriter.build_copy_request(
        plan,
        {"ep1": EpisodeMaterial(number=1, asr=_EP1_ASR)},
        _settings(genre, directives),
        mode_label=MODE_LABELS[mode],
        angle_block=_ANGLE,
    )


def _flow(
    genre: str, directives: str = "", prompts: dict[str, str] | None = None
) -> tuple[str, str]:
    return flow_prompt.build_flow_request(
        _EPISODES,
        project_name=_PROJECT,
        angle_block=_ANGLE,
        style_directives=directives,
        genre=genre,
        prompts=prompts,
    )


_CASES: list[tuple[str, Callable[[], tuple[str, str]]]] = [
    ("01_script_revenge", lambda: _script("逆袭爽剧")),
    ("02_script_sweet_style", lambda: _script("甜宠言情", "节奏放慢，先甜后刀。")),
    (
        "03_script_suspense_override",
        lambda: _script(
            "悬疑推理",
            prompts={"prompt.scriptwriter_system": "【覆盖结构】只输出合法剧本 JSON。"},
        ),
    ),
    (
        "04_script_costume_fundamentals_override",
        lambda: _script(
            "古装权谋",
            prompts={"prompt.scriptwriter_fundamentals": "【覆盖基本功】只讲转写里有的。"},
        ),
    ),
    ("05_copy_full_revenge", lambda: _copy("full_narration", "逆袭爽剧")),
    ("06_copy_cross_sweet", lambda: _copy("cross_narration", "甜宠言情")),
    ("07_copy_ultra_suspense", lambda: _copy("ultra_short_hook", "悬疑推理")),
    ("08_copy_dual_workplace", lambda: _copy("dual_host_chat", "都市职场")),
    ("09_copy_monologue_growth", lambda: _copy("inner_monologue", "女性成长")),
    ("10_copy_intro_era", lambda: _copy("intro_narration", "年代生活")),
    ("11_flow_revenge", lambda: _flow("逆袭爽剧")),
    (
        "12_flow_era_override",
        lambda: _flow(
            "年代生活",
            "口语一点，别用书面总结句。",
            prompts={"prompt.flow_system": "【覆盖整篇】只输出 JSON 句子表。"},
        ),
    ),
]


@pytest.mark.parametrize(("name", "build"), _CASES, ids=[case[0] for case in _CASES])
def test_rendered_prompt_matches_fixture(
    name: str, build: Callable[[], tuple[str, str]]
) -> None:
    system, user = build()
    system_path = _FIXTURES / f"{name}.system.txt"
    user_path = _FIXTURES / f"{name}.user.txt"
    if os.environ.get("PROMPT_SNAPSHOT_UPDATE") == "1":
        _FIXTURES.mkdir(parents=True, exist_ok=True)
        system_path.write_text(system, encoding="utf-8")
        user_path.write_text(user, encoding="utf-8")
        return
    assert system == system_path.read_text(encoding="utf-8"), f"system 变了：{name}"
    assert user == user_path.read_text(encoding="utf-8"), f"user 变了：{name}"


