"""风格种子接线：注入合并、off 基线、选段偏移条件块。

种子是声口差异化（视频号高相似限流的合规对策）；注入点在
``_inject_run_settings``——钉住风格档让分支在空转写下也走到（pinned 短路），
DB 触点全部桩掉，测的是种子逻辑不是收集链。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from dramaclip.engines.narration import angles, style_seed


def _run_inject(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    settings: dict[str, str],
) -> dict[str, str]:
    """最小上下文跑一遍 _inject_run_settings，返回 settings（原地改）。"""
    from types import SimpleNamespace

    import dramaclip.engines.narration.script_driver as script_driver
    from dramaclip.flows import narration as flows_narration
    from dramaclip.infra.storage.repos import analysis as analysis_repo
    from dramaclip.infra.storage.repos import projects as projects_repo

    def _fake_resolve(_settings, _episodes, **_kwargs):
        return {"directives": "悬疑档指令"}

    monkeypatch.setattr(script_driver, "resolve_run_style", _fake_resolve)
    monkeypatch.setattr(projects_repo, "get", lambda _conn, _pid: {"name": "测试剧"})
    monkeypatch.setattr(
        analysis_repo, "get", lambda _conn, _eid: {"genre": "都市"}
    )
    monkeypatch.setattr(flows_narration, "_collect_episode_inputs", lambda *_a, **_k: [])
    monkeypatch.setattr(flows_narration, "llm_trace_dir", lambda _ctx: tmp_path)
    # 钉住风格：pinned=True 让分支在 episode_inputs 为空时也走到
    settings.setdefault("narration.style_id", "suspense")
    context = SimpleNamespace(
        conn=None, notifier=SimpleNamespace(log=lambda *_a: None), data_dir=tmp_path
    )
    flows_narration._inject_run_settings(
        context,  # type: ignore[arg-type]
        settings,
        [{"id": "e1", "project_id": "p1", "status": "done", "number": 1}],
        ["full_narration"],
    )
    return settings


def test_inject_merges_seed_and_records_id(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """种子并进 _style_directives，id/text 单独落 settings（配方场合/trace 用）。"""
    settings = _run_inject(monkeypatch, tmp_path, {})
    directives = str(settings.get("_style_directives") or "")
    assert "悬疑档指令" in directives
    assert style_seed.SEED_PREFIX in directives, "种子必须并进指令串"
    assert settings["_style_seed_id"] in style_seed.SEED_SPACE
    assert style_seed.SEED_SPACE[str(settings["_style_seed_id"])] == str(
        settings["_style_seed_text"]
    ).removeprefix(style_seed.SEED_PREFIX)


def test_inject_seed_off_keeps_directives_pure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """off：指令串不带种子——对拍基线与历史行为逐字节同路。"""
    settings = _run_inject(monkeypatch, tmp_path, {"narration.style_seed": "off"})
    assert settings["_style_directives"] == "悬疑档指令"
    assert settings["_style_seed_id"] == ""
    assert settings["_style_seed_text"] == ""


# ----------------------------------------------------------------- 选段偏移条件块


class _CaptureClient:
    """抓 user_prompt 的桩客户端（空 angles 让选题报错结束，提示词已到手）。"""

    def __init__(self) -> None:
        self.user = ""

    def chat_json(self, _system: str, user: str, **_k: Any) -> dict[str, Any]:
        self.user = user
        return {"angles": []}


def _capture_angle_prompt(
    monkeypatch: pytest.MonkeyPatch, settings: dict[str, str]
) -> str:
    """抓选题提示词。

    集必须带非空台词段：``segments: []`` 会让 select_angles 在「选题无米下锅」处
    提前抛出，根本走不到 LLM 往返，captured 提示词恒为空串——on 侧断言会假失败、
    off 侧「空串不含取材偏移」会假阳性通过。给足台词让流程真正走到 chat_json。
    """
    client = _CaptureClient()
    monkeypatch.setattr(angles, "client_for", lambda *_a, **_k: client)
    episode = {
        "number": 1,
        "duration": 12.0,
        "segments": [
            {"start": 0.0, "end": 4.0, "text": "开场：他以为自己赢了。"},
            {"start": 4.0, "end": 8.0, "text": "反转：对方亮出底牌。"},
            {"start": 8.0, "end": 12.0, "text": "钩子：一句没说完的话。"},
        ],
    }
    with pytest.raises(ValueError):
        angles.select_angles(
            "full_narration",
            mode_label="全片解说",
            k=1,
            episode_inputs=[episode],
            settings=settings,
            excluded=[],
        )
    return client.user


def test_angle_shift_off_keeps_prompt_clean(monkeypatch: pytest.MonkeyPatch) -> None:
    """默认关：选题提示词不带偏移块——出厂行为不变。"""
    user = _capture_angle_prompt(monkeypatch, {"_project_name": "测试剧"})
    assert "取材偏移" not in user


def test_angle_shift_on_injects_avoid_classic(monkeypatch: pytest.MonkeyPatch) -> None:
    """开启：偏移块进选题提示词，钩子吸引力约束同步保留。"""
    user = _capture_angle_prompt(
        monkeypatch, {"_project_name": "测试剧", "narration.angle_shift": "1"}
    )
    assert "取材偏移" in user
    assert "次级冲突" in user
    assert "钩子吸引力要求不放松" in user
