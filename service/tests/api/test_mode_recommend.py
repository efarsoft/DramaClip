"""mode_recommend：AI 模式推荐的缓存、校验与兜底。

三块判据：①缓存语义——命中不调 LLM，refresh 才重算并覆盖；②合法性——
菜单外的模式剔除、不足三个按通用序补位且补位如实标注；③兜底——LLM 未配置/
不可用/返回不合法都回静态三件套（模型稳定性由用户选型保障，推荐不掺保底位）。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import narration as narration_api
from dramaclip.engines.narration import mode_meta, mode_recommend, mode_templates
from dramaclip.engines.semantic.llm_client import LlmUnavailable
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.rpc import RpcDomainError
from tests.llm_stub import FakeLlm, patch_client_for

# 走 fake_llm 的用例都要过工厂的 configured 判定：给一条形似的端点配置，
# 未配置那条用例单独留着 `{}`。
_LLM_SETTINGS = {"llm.base_url": "http://llm.test/v1", "llm.model": "m"}


class _FakeLlm(FakeLlm):
    instances: list[_FakeLlm] = []
    reply: Any = {}

    def __init__(self, _config: object, timeout_s: float = 60.0) -> None:
        super().__init__()
        self.timeout_s = timeout_s
        _FakeLlm.instances.append(self)

    def produce(self, _system: str, user: str) -> Any:
        self.last_system = _system
        self.last_user = user
        if isinstance(_FakeLlm.reply, Exception):
            raise _FakeLlm.reply
        return _FakeLlm.reply


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch) -> type[_FakeLlm]:
    _FakeLlm.instances = []
    _FakeLlm.reply = {"modes": []}

    patch_client_for(monkeypatch, mode_recommend, _FakeLlm)
    return _FakeLlm


def _project_with_analysis(memory_db: sqlite3.Connection, tmp_path: Path) -> str:
    project = projects_repo.create(memory_db, "剧", str(tmp_path))
    project_id = str(project["id"])
    episodes_repo.replace_all(
        memory_db,
        project_id,
        [
            {"episode_number": 1, "source_path": str(tmp_path / "ep1.mp4"), "duration": 60.0},
            {"episode_number": 2, "source_path": str(tmp_path / "ep2.mp4"), "duration": 60.0},
        ],
    )
    for episode in episodes_repo.list_by_project(memory_db, project_id):
        analysis_repo.upsert(
            memory_db,
            str(episode["id"]),
            asr_segments='[{"start":0,"end":1,"text":"台词","words":[]}]',
            scene_data="[]",
            audio_features="{}",
            highlights=json.dumps(
                [
                    {"start": 0, "end": 5, "score": 9.0, "reason": "顶罪受辱"},
                    {"start": 30, "end": 40, "score": 8.0, "reason": "龙王觉醒反杀"},
                ]
            ),
            genre="逆袭爽剧",
        )
    return project_id


def _recommend(
    memory_db: sqlite3.Connection,
    project_id: str,
    settings: dict[str, str],
    *,
    refresh: bool,
) -> dict:
    """api 层同款 IO 包装：读好数据递进纯函数核心，再把缓存载荷写回。"""
    episodes = episodes_repo.list_by_project(memory_db, project_id)
    analysis_by_id = {
        str(ep["id"]): analysis_repo.get(memory_db, str(ep["id"])) for ep in episodes
    }
    cache_raw = projects_repo.get_settings(memory_db, project_id).get(mode_recommend.CACHE_KEY)
    result, payload = mode_recommend.recommend(
        cache_raw, episodes, analysis_by_id, settings, refresh=refresh
    )
    if payload is not None:
        projects_repo.update_settings(memory_db, project_id, {mode_recommend.CACHE_KEY: payload})
    return result


def test_llm_recommendation_cached_until_refresh(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    project_id = _project_with_analysis(memory_db, tmp_path)
    fake_llm.reply = {
        "modes": [
            {"mode": "dialogue_narration", "reason": "反转弧完整"},
            {"mode": "cross_narration", "reason": "打脸节点密"},
            {"mode": "full_narration", "reason": "冲突密度最高"},
        ]
    }

    first = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)
    assert [m["mode"] for m in first["modes"]] == [
        "dialogue_narration",
        "cross_narration",
        "full_narration",
    ]
    assert first["genre"] == "逆袭爽剧"

    cached = projects_repo.get_settings(memory_db, project_id)["mode_recommendation"]
    assert cached == first, "推荐必须随项目落缓存"

    second = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)
    assert second == first
    assert len(fake_llm.instances) == 1, "缓存命中不再调 LLM"

    _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=True)
    assert len(fake_llm.instances) == 2, "refresh 显式重算"


def test_prompt_carries_genre_and_highlight_reasons(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    project_id = _project_with_analysis(memory_db, tmp_path)
    fake_llm.reply = {"modes": []}
    _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)
    user = fake_llm.instances[0].last_user
    assert "逆袭爽剧" in user and "顶罪受辱" in user, "推荐依据必须真喂给 LLM"


def test_invalid_modes_filtered_and_padded(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    project_id = _project_with_analysis(memory_db, tmp_path)
    fake_llm.reply = {
        "modes": [
            {"mode": "nope", "reason": "菜单外"},
            {"mode": "dialogue_narration", "reason": "合法"},
            {"mode": "dialogue_narration", "reason": "重复"},
        ]
    }

    result = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)

    modes = [m["mode"] for m in result["modes"]]
    assert len(modes) == 3
    assert modes[0] == "dialogue_narration"
    assert "补位" in result["modes"][1]["reason"], "补位项如实标注，不冒充 AI 判断"


def test_llm_unavailable_falls_back(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    project_id = _project_with_analysis(memory_db, tmp_path)
    fake_llm.reply = LlmUnavailable("读超时")

    result = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)

    assert [m["mode"] for m in result["modes"]] == mode_recommend._FALLBACK_ORDER
    assert "LLM 不可用" in result["modes"][0]["reason"]


def test_invalid_llm_reply_falls_back_with_named_copy_and_trace(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    fake_llm: type[_FakeLlm],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """LLM 抛（返回形状坏了）：回退照旧，但异常类名不许上界面。

    原先写的是 `f"返回不合法（{type(exc).__name__}）"`，用户看到的是
    「补位（返回不合法（ValidationError））」——内部话术当推荐理由；同时这条
    回退一行日志都没有，推荐结果凭空换了来源无人负责。两头都要钉住。
    """
    project_id = _project_with_analysis(memory_db, tmp_path)
    fake_llm.reply = ValueError("mode 必须是字符串")

    with caplog.at_level("WARNING", logger="dramaclip.engines.narration.mode_recommend"):
        result = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)

    reasons = " ".join(str(m["reason"]) for m in result["modes"])
    assert "ValueError" not in reasons, f"异常类名漏进用户文案：{reasons}"
    assert "不合法" in reasons, reasons
    assert "mode 必须是字符串" in caplog.text, f"回退没落日志：{caplog.text}"


def test_unconfigured_llm_never_constructed(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = _project_with_analysis(memory_db, tmp_path)
    result = _recommend(memory_db, project_id, {}, refresh=False)
    assert [m["mode"] for m in result["modes"]] == mode_recommend._FALLBACK_ORDER


def test_retired_mode_is_off_the_menu_and_never_recommended(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    """已下线模式（高光混剪）不进菜单、id 与中文标签都映射不上——真机实锤回归：
    它曾从全量标签表混进菜单，LLM 选了它、出片页自动勾上，生成方案即
    「模式暂未支持: highlight_cut」；2026-11-12 已完全移除，本用例同时守卫
    「下次下线」也走同一套滤网。"""
    project_id = _project_with_analysis(memory_db, tmp_path)
    fake_llm.reply = {
        "modes": [
            {"mode": "highlight_cut", "reason": "退役 id"},
            {"mode": "高光混剪", "reason": "退役标签"},
            {"mode": "dialogue_narration", "reason": "合法"},
        ]
    }

    result = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)

    system = fake_llm.instances[0].last_system
    assert "highlight_cut" not in system, "菜单里不该有退役模式 id"
    assert not any(line.endswith(": 高光混剪") for line in system.splitlines()), (
        "退役模式的菜单行不该出现（模板卡「跨集高光混剪」是另一张合法卡）"
    )
    assert "纯原片剪辑" in system, "可供应模式要在菜单里"
    assert "字幕金句流" not in system, "已下线模式（2026-12-07）不该进菜单"
    modes = [m["mode"] for m in result["modes"]]
    assert "highlight_cut" not in modes
    assert modes[0] == "dialogue_narration"
    assert len(modes) == 3, "剔掉退役项后按通用序补足三个"
    assert "已剔除退役模式" not in " ".join(m["reason"] for m in result["modes"]), (
        "这轮是 LLM 现算被滤，补位理由沿用既有文案"
    )


def test_cached_recommendation_with_retired_mode_is_purified_and_rewritten(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    """老缓存带着已下线模式：读到就净化（剔除+补足三个）并写回缓存，不再每次当坏缓存。"""
    project_id = _project_with_analysis(memory_db, tmp_path)
    projects_repo.update_settings(
        memory_db,
        project_id,
        {
            "mode_recommendation": {
                "modes": [
                    {"mode": "raw_clip", "reason": "原声强"},
                    {"mode": "highlight_cut", "reason": "退役残留"},
                    {"mode": "dialogue_narration", "reason": "叙事"},
                ],
                "genre": "逆袭爽剧",
                "at": 1,
            }
        },
    )

    result = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)

    modes = [m["mode"] for m in result["modes"]]
    assert "highlight_cut" not in modes
    assert modes[0] == "raw_clip" and modes[1] == "dialogue_narration"
    assert len(modes) == 3, "净化后补足三个"
    assert "已剔除不可用模式" in result["modes"][2]["reason"]
    rewritten = projects_repo.get_settings(memory_db, project_id)["mode_recommendation"]
    assert "highlight_cut" not in [m["mode"] for m in rewritten["modes"]], "净化结果要落回缓存"
    assert len(fake_llm.instances) == 0, "读缓存净化不该惊动 LLM"
    again = _recommend(memory_db, project_id, _LLM_SETTINGS, refresh=False)
    assert again == result, "净化后的缓存照常命中"


def test_hidden_builtin_is_off_menu_and_old_cache_is_purified(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    """软下架不是只藏网格：AI 菜单、LLM 结果、fallback、旧缓存都不能再把它捞回来。"""
    project_id = _project_with_analysis(memory_db, tmp_path)
    settings = {
        **_LLM_SETTINGS,
        mode_meta.SETTINGS_KEY: json.dumps({"raw_clip": {"hidden": True}}),
    }
    fake_llm.reply = {
        "modes": [
            {"mode": "raw_clip", "reason": "不该出现"},
            {"mode": "dialogue_narration", "reason": "叙事"},
            {"mode": "cross_narration", "reason": "交替"},
        ]
    }
    result = _recommend(memory_db, project_id, settings, refresh=False)
    assert "raw_clip" not in [m["mode"] for m in result["modes"]]
    assert "纯原片剪辑" not in fake_llm.instances[0].last_system

    projects_repo.update_settings(
        memory_db,
        project_id,
        {
            "mode_recommendation": {
                "modes": [
                    {"mode": "raw_clip", "reason": "旧缓存"},
                    {"mode": "dialogue_narration", "reason": "叙事"},
                    {"mode": "cross_narration", "reason": "交替"},
                ],
                "genre": "逆袭爽剧",
                "at": 1,
            }
        },
    )
    fake_llm.instances.clear()
    cached = _recommend(memory_db, project_id, settings, refresh=False)
    assert "raw_clip" not in [m["mode"] for m in cached["modes"]]
    assert "已剔除不可用模式" in " ".join(m["reason"] for m in cached["modes"])
    assert fake_llm.instances == [], "读缓存净化不该惊动 LLM"


def test_active_variant_enters_the_menu_and_can_be_recommended(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    """变体与内置卡同权：LLM 菜单能看到它，也能直接返回变体 id。"""
    project_id = _project_with_analysis(memory_db, tmp_path)
    table, variant = mode_templates.create(
        {},
        base="intro_narration",
        label="片头·悬念加强版",
        briefs={"brief.intro_hook": "第一句必须是悬念问句"},
    )
    settings = {**_LLM_SETTINGS, mode_templates.SETTINGS_KEY: mode_templates.dump(table)}
    fake_llm.reply = {
        "modes": [
            {"mode": variant.id, "reason": "钩子更狠"},
            {"mode": "dialogue_narration", "reason": "叙事"},
            {"mode": "cross_narration", "reason": "交替"},
        ]
    }
    result = _recommend(memory_db, project_id, settings, refresh=False)
    assert variant.id in [m["mode"] for m in result["modes"]]
    assert "片头·悬念加强版" in fake_llm.instances[0].last_system


def test_archived_or_hidden_base_variant_never_enters_recommendation(
    memory_db: sqlite3.Connection, tmp_path: Path, fake_llm: type[_FakeLlm]
) -> None:
    """归档变体不可推荐；基础模式被隐藏时，它的变体也一并不可推荐。"""
    project_id = _project_with_analysis(memory_db, tmp_path)
    table, variant = mode_templates.create(
        {},
        base="intro_narration",
        label="片头·悬念加强版",
        briefs={"brief.intro_hook": "第一句必须是悬念问句"},
    )
    archived = mode_templates.set_archived(table, variant.id, True)
    cases = (
        {mode_templates.SETTINGS_KEY: mode_templates.dump(archived)},
        {
            mode_templates.SETTINGS_KEY: mode_templates.dump(table),
            mode_meta.SETTINGS_KEY: json.dumps({"intro_narration": {"hidden": True}}),
        },
    )
    for extra in cases:
        fake_llm.instances.clear()
        fake_llm.reply = {
            "modes": [
                {"mode": variant.id, "reason": "不该出现"},
                {"mode": "dialogue_narration", "reason": "叙事"},
                {"mode": "cross_narration", "reason": "交替"},
            ]
        }
        result = _recommend(memory_db, project_id, {**_LLM_SETTINGS, **extra}, refresh=True)
        assert variant.id not in [m["mode"] for m in result["modes"]]
        assert "片头·悬念加强版" not in fake_llm.instances[0].last_system


def test_rpc_rejects_missing_project(memory_db: sqlite3.Connection, tmp_path: Path) -> None:
    context = SimpleNamespace(conn=memory_db, settings={}, data_dir=tmp_path, work_dir=tmp_path)
    with pytest.raises(RpcDomainError, match="项目不存在"):
        narration_api.recommend_modes(context, {"project_id": "nope"})
