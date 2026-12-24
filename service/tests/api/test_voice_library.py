"""A 线验收（0.2.8 音色库内核）：建卡 / 列卡 / 改名 / 归档 / 绑定 / 旧设置回填。

守的是方案 §4 的四条硬口径，每条都对应一个「不这样写就会静默变声」的坑：

1. 建 `reference` 卡必须把音频**复制**成 `voices/<id>/seed.wav` 并现算内容摘要——
   引用原路径的话，用户删了源文件、内容摘要就永远算不出来。
2. 改名只动名字，内容摘要不变——老项目引用的那一条不能变声。
3. 归档是软删：行留着、seed 留着，被项目绑着也不拦，但要在回执里说清后果。
4. 回填**不改写旧设置值**，且只回填一次（`voice.migrated_v1`）。
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from dramaclip.api import voice as voice_api
from dramaclip.engines.tts import voice_chain
from dramaclip.flows import voice_library
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.infra.storage.repos import settings as settings_repo
from dramaclip.infra.storage.repos import voice_profiles as profiles_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcDomainError

#: 造一段「像人声一样能用」的参考音：5 秒、22050Hz、有起伏的正弦。
_SR = 22050


def _speech_like(path: Path, *, seconds: float = 5.0, amplitude: float = 0.3) -> Path:
    """造一段「像人声一样能用」的参考音：音节起伏 + 句间停顿 + 极低噪底。

    必须带停顿：`reference_qc` 的 SNR 是「语音帧 vs 最安静 10% 帧」的能量差，
    一条持续正弧音没有安静帧，会被判成底噪太大——那是造数的问题，不是被测代码。
    """
    import soundfile as sf

    t = np.arange(int(_SR * seconds)) / _SR
    gate = (np.sin(2 * np.pi * 2.5 * t) > -0.2).astype("float32")
    tone = amplitude * np.sin(2 * np.pi * 220 * t) * (0.6 + 0.4 * np.sin(2 * np.pi * 7 * t))
    rng = np.random.default_rng(7)
    signal = tone * gate + rng.normal(0, 1e-4, t.size)
    sf.write(str(path), signal.astype("float32"), _SR)
    return path


def _silence(path: Path, *, seconds: float = 5.0) -> Path:
    import soundfile as sf

    sf.write(str(path), np.zeros(int(_SR * seconds), dtype="float32"), _SR)
    return path


@pytest.fixture
def ctx(memory_db: sqlite3.Connection, tmp_path: Path) -> Iterator[SimpleNamespace]:
    logs: list[str] = []
    yield SimpleNamespace(
        conn=memory_db,
        settings={},
        notifier=Notifier(lambda event: logs.append(str(event.get("message") or event))),
        data_dir=tmp_path / "data",
        logs=logs,
    )


def _project(ctx: SimpleNamespace, name: str = "测试剧") -> str:
    return str(projects_repo.create(ctx.conn, name, f"D:/media/{name}")["id"])


# --------------------------------------------------------------- 建卡


def test_create_reference_copies_seed_and_fingerprints(ctx: SimpleNamespace) -> None:
    """①真源是 voices/<id>/seed.wav，不是用户给的原路径；内容摘要读得出来。"""
    src = _speech_like(ctx.data_dir.parent / "src.wav")
    view = voice_api.create(
        ctx, {"name": "女主", "engine": "audiocpp", "path": str(src)}
    )
    seed = voice_library.seed_path(ctx.data_dir, str(view["id"]))
    assert seed.is_file()
    assert seed.read_bytes() == src.read_bytes()
    assert view["fingerprint"] == voice_library.fingerprint_of(seed)
    assert len(view["fingerprint"]) == 64
    assert view["kind"] == "reference"
    assert view["payload"].endswith("/seed.wav")
    assert view["usable"] is True
    assert view["referenced_by"] == 0
    assert view["is_builtin"] is False


def test_create_rejects_bad_params(ctx: SimpleNamespace) -> None:
    """②path/payload 二选一、name+engine 必填、预设卡 kind 受限——都在 RPC 口拦。"""
    src = _speech_like(ctx.data_dir.parent / "src.wav")
    with pytest.raises(RpcDomainError) as both:
        voice_api.create(
            ctx, {"name": "x", "engine": "audiocpp", "path": str(src), "payload": "zf_xiaoxiao"}
        )
    assert both.value.code == voice_api._ERR_VOICE_INVALID
    with pytest.raises(RpcDomainError):
        voice_api.create(ctx, {"name": "", "engine": "audiocpp", "payload": "zf_xiaoxiao"})
    with pytest.raises(RpcDomainError):
        voice_api.create(ctx, {"name": "x", "engine": "audiocpp", "payload": "zf_xiaoxiao"})
    with pytest.raises(RpcDomainError):
        voice_api.create(
            ctx, {"name": "x", "engine": "audiocpp", "payload": "zf_xiaoxiao", "kind": "reference"}
        )


def test_create_source_file_missing_is_invalid(ctx: SimpleNamespace) -> None:
    with pytest.raises(RpcDomainError) as exc:
        voice_api.create(ctx, {"name": "x", "engine": "audiocpp", "path": "D:/nope.wav"})
    assert exc.value.code == voice_api._ERR_VOICE_INVALID


def test_create_preset_cloud_marks_volatile(ctx: SimpleNamespace) -> None:
    """③云端预设标 volatile：换机器/供应商下线就会变声，界面要能说清。"""
    view = voice_api.create(
        ctx,
        {
            "name": "Xiaoxiao",
            "engine": "edge",
            "payload": "zh-CN-XiaoxiaoNeural",
            "kind": "preset.cloud",
        },
    )
    assert view["volatile"] is True
    assert view["usable"] is True
    local = voice_api.create(
        ctx,
        {
            "name": "zf_xiaoxiao",
            "engine": "audiocpp",
            "payload": "zf_xiaoxiao",
            "kind": "preset.local",
        },
    )
    assert local["volatile"] is False


def test_silent_reference_is_unusable_with_reason(ctx: SimpleNamespace) -> None:
    """④静音参考音建得出来（用户有权建），但 usable=false 且带人话原因，绑定时拒绝。"""
    src = _silence(ctx.data_dir.parent / "silence.wav")
    view = voice_api.create(ctx, {"name": "空轨", "engine": "audiocpp", "path": str(src)})
    assert view["qc"]["usable"] is False
    assert "静音" in view["qc"]["reason"]
    assert view["usable"] is False
    project_id = _project(ctx)
    with pytest.raises(RpcDomainError):
        voice_api.bind_project(
            ctx, {"project_id": project_id, "voice_profile_id": view["id"]}
        )


# --------------------------------------------------------- 改名 / 归档


def test_rename_keeps_fingerprint(ctx: SimpleNamespace) -> None:
    """②改名不动内容摘要：引用它的老项目声音不变。"""
    src = _speech_like(ctx.data_dir.parent / "src.wav")
    created = voice_api.create(ctx, {"name": "女主", "engine": "audiocpp", "path": str(src)})
    renamed = voice_api.update(ctx, {"profile_id": created["id"], "name": "苏晚"})
    assert renamed["name"] == "苏晚"
    assert renamed["fingerprint"] == created["fingerprint"]


def test_update_requires_something_and_known_id(ctx: SimpleNamespace) -> None:
    src = _speech_like(ctx.data_dir.parent / "src.wav")
    created = voice_api.create(ctx, {"name": "女主", "engine": "audiocpp", "path": str(src)})
    with pytest.raises(RpcDomainError) as empty:
        voice_api.update(ctx, {"profile_id": created["id"]})
    assert empty.value.code == voice_api._ERR_VOICE_INVALID
    with pytest.raises(RpcDomainError) as missing:
        voice_api.update(ctx, {"profile_id": "vp_nope", "name": "x"})
    assert missing.value.code == voice_api._ERR_VOICE_NOT_FOUND


def test_archive_hides_card_but_counts_references(ctx: SimpleNamespace) -> None:
    """③归档软删：默认列表看不到，include_archived 看得到，回执说清还有几个项目绑着。"""
    src = _speech_like(ctx.data_dir.parent / "src.wav")
    created = voice_api.create(ctx, {"name": "女主", "engine": "audiocpp", "path": str(src)})
    project_id = _project(ctx)
    voice_api.bind_project(ctx, {"project_id": project_id, "voice_profile_id": created["id"]})
    receipt = voice_api.archive(ctx, {"profile_id": created["id"]})
    assert receipt["referenced_by"] == 1
    assert receipt["archived_at"] is not None
    names = [item["id"] for item in voice_library.list_view(ctx)]
    assert created["id"] not in names
    with_archived = [item["id"] for item in voice_library.list_view(ctx, include_archived=True)]
    assert created["id"] in with_archived
    # seed 留着：再导回来还认得出是同一段声音
    assert voice_library.seed_path(ctx.data_dir, str(created["id"])).is_file()
    # 归档之后不许再绑
    other = _project(ctx, "第二个项目")
    with pytest.raises(RpcDomainError):
        voice_api.bind_project(ctx, {"project_id": other, "voice_profile_id": created["id"]})


# ------------------------------------------------------------- 绑定


def test_bind_and_unbind_project(ctx: SimpleNamespace) -> None:
    """④绑定写在 projects.voice_profile_id；解绑回空串=旧三级回退，不是「没声音」。"""
    src = _speech_like(ctx.data_dir.parent / "src.wav")
    created = voice_api.create(ctx, {"name": "女主", "engine": "audiocpp", "path": str(src)})
    project_id = _project(ctx)
    bound = voice_api.bind_project(
        ctx, {"project_id": project_id, "voice_profile_id": created["id"]}
    )
    assert bound == {
        "project_id": project_id,
        "voice_profile_id": created["id"],
        "name": "女主",
    }
    assert profiles_repo.project_voice_id(ctx.conn, project_id) == created["id"]
    freed = voice_api.bind_project(ctx, {"project_id": project_id, "voice_profile_id": None})
    assert freed["voice_profile_id"] == ""
    assert profiles_repo.project_voice_id(ctx.conn, project_id) == ""


def test_bind_unknown_project_or_voice(ctx: SimpleNamespace) -> None:
    with pytest.raises(RpcDomainError) as no_project:
        voice_api.bind_project(ctx, {"project_id": "p_nope", "voice_profile_id": None})
    assert no_project.value.code == voice_api._ERR_PROJECT_NOT_FOUND
    project_id = _project(ctx)
    with pytest.raises(RpcDomainError):
        voice_api.bind_project(ctx, {"project_id": project_id, "voice_profile_id": "vp_nope"})


# --------------------------------------------------------- 旧设置回填


def test_migrate_legacy_reads_all_shapes(ctx: SimpleNamespace) -> None:
    """旧设置值按形态回填：参考音建 reference、本地预置建 preset.local、云端建 preset.cloud；
    空值不建卡，且设置值原样不动。"""
    cluster = _speech_like(ctx.data_dir.parent / "cluster.wav")
    settings_repo.set_value(ctx.conn, "tts.voice.audiocpp", str(cluster))
    settings_repo.set_value(ctx.conn, "tts.voice.audiocpp.a", "zf_xiaoxiao")
    settings_repo.set_value(ctx.conn, "tts.voice.audiocpp.b", "")
    settings_repo.set_value(ctx.conn, "tts.voice.edge", "zh-CN-XiaoxiaoNeural")

    result = voice_library.migrate_legacy(ctx)
    assert result == {"migrated": True, "created": 3, "skipped": ""}

    cards = {item["name"]: item for item in voice_library.list_view(ctx)}
    assert len(cards) == 3
    cluster_card = cards["本剧自动提取 · audiocpp"]
    assert cluster_card["kind"] == "reference"
    assert cluster_card["source"] == "auto"
    assert cluster_card["fingerprint"]
    # 非空的 .a 是对谈的一声部，预置音色建成自己的本地卡
    assert cards["对谈 A · zf_xiaoxiao"]["kind"] == "preset.local"
    assert cards["对谈 A · zf_xiaoxiao"]["volatile"] is False
    # 空的 .b 不建卡：默认值就是空串，建了只会多一张空卡
    assert "对谈 B · audiocpp" not in cards
    edge_card = cards["zh-CN-XiaoxiaoNeural · edge"]
    assert edge_card["kind"] == "preset.cloud"
    assert edge_card["volatile"] is True

    # 旧链路照常读设置：回填不是搬家
    assert settings_repo.get_all(ctx.conn)["tts.voice.audiocpp.a"] == "zf_xiaoxiao"
    assert settings_repo.get_all(ctx.conn)["tts.voice.audiocpp"] == str(cluster)


def test_migrate_legacy_is_idempotent(ctx: SimpleNamespace) -> None:
    settings_repo.set_value(ctx.conn, "tts.voice.audiocpp", "zf_xiaoxiao")
    assert voice_library.migrate_legacy(ctx)["created"] == 1
    second = voice_library.migrate_legacy(ctx)
    assert second == {"migrated": False, "created": 0, "skipped": "已回填过"}
    assert len(voice_library.list_view(ctx)) == 1


# ------------------------------------------------------------- 解析链


def _profile(**over: object) -> dict[str, object]:
    base: dict[str, object] = {
        "id": "vp_0000aaaa",
        "name": "女主",
        "engine": "audiocpp",
        "kind": "reference",
        "payload": "data/voices/vp_0000aaaa/seed.wav",
        "fingerprint": "0123456789abcdef",
        "lang": "zh",
        "volatile": False,
        "archived_at": None,
        "qc": {"usable": True},
    }
    base.update(over)
    return base


def test_resolve_order_explicit_then_profile_then_settings() -> None:
    """⑤顺序：显式 → 项目绑定 → tts.voice.<engine> → tts.voice。"""
    settings = {"tts.voice.audiocpp": "engine-level", "tts.voice": "legacy-level"}
    explicit = voice_chain.resolve(engine="audiocpp", settings=settings, explicit="line-level")
    assert explicit.source == "explicit"
    picked = voice_chain.resolve(engine="audiocpp", settings=settings, profile=_profile())
    assert (picked.voice, picked.source) == ("data/voices/vp_0000aaaa/seed.wav", "profile")
    assert voice_chain.resolve(engine="audiocpp", settings=settings).source == "engine_key"
    assert voice_chain.resolve(engine="edge", settings=settings).voice == "legacy-level"
    assert voice_chain.resolve(engine="edge", settings={}).source == "none"


def test_resolve_raises_instead_of_silently_switching(ctx: SimpleNamespace) -> None:
    """⑤三处静默换声一律报错：经归档、语种不符、引擎不符。"""
    with pytest.raises(voice_chain.VoiceUnavailable) as archived:
        voice_chain.resolve(engine="audiocpp", settings={}, profile=_profile(archived_at=1))
    assert archived.value.code == voice_chain.ERR_VOICE_UNAVAILABLE
    with pytest.raises(voice_chain.VoiceUnavailable) as lang:
        voice_chain.resolve(engine="audiocpp", settings={}, profile=_profile(lang="en"))
    assert lang.value.code == voice_chain.ERR_VOICE_LANG
    with pytest.raises(voice_chain.VoiceUnavailable):
        voice_chain.resolve(engine="edge", settings={}, profile=_profile())
    # 旁白链路允许覆盖引擎（试听会真去用卡自己的引擎），但要如实回填 engine
    override = voice_chain.resolve(
        engine="edge", settings={}, profile=_profile(), allow_engine_override=True
    )
    assert override.engine == "audiocpp"


def test_cache_tag_only_when_profile_bound() -> None:
    """⑤缓存身份：没绑卡时键逐字节不变（历史缓存不作废），绑了才追加 id8@fp8。"""
    assert voice_chain.resolve(engine="edge", settings={}).cache_tag == ""
    assert voice_chain.resolve(engine="audiocpp", settings={}, profile=_profile()).cache_tag == (
        "vp_0000a@01234567"
    )


def test_usable_rules() -> None:
    assert voice_chain.usable(_profile()) is True
    assert voice_chain.usable(_profile(archived_at=1)) is False
    assert voice_chain.usable(_profile(kind="designed")) is False
    assert voice_chain.usable(_profile(kind="cloud_live")) is False
    assert voice_chain.usable(_profile(qc={"usable": False})) is False
    # 预设卡没有质检，不该因为 qc 空被判不可用
    assert voice_chain.usable(_profile(kind="preset.cloud", qc={})) is True


def test_preview_and_export_take_the_same_voice(ctx: SimpleNamespace) -> None:
    """⑤试听与出片共用一个解析函数：同一个卡、同一把嗓子、同一个缓存身份。

    这条是产品卖点的单测形态——「听到的就是会用的」。两边只要各写一份取音色
    逻辑，迟早分叉：试听听 A、出片用 B，用户挑完才发现。
    """
    from dramaclip.api import tts as tts_api
    from dramaclip.engines.narration import synthesis

    created = voice_api.create(
        ctx,
        {
            "name": "Xiaoxiao",
            "engine": "edge",
            "payload": "zh-CN-XiaoxiaoNeural",
            "kind": "preset.cloud",
        },
    )
    profile = profiles_repo.get(ctx.conn, str(created["id"]))
    models_dir = ctx.data_dir / "models"

    preview_voice, preview_engine = tts_api._resolve_choice(
        ctx, "edge", {"profile_id": created["id"]}, models_dir
    )
    pool = synthesis._EnginePool(  # noqa: SLF001 - 出片侧的唯一入口就是这个池
        "edge", models_dir, None, profile=profile
    )
    assert preview_voice == pool.voice_for({}) == "zh-CN-XiaoxiaoNeural"
    assert preview_engine == "edge"
    assert voice_chain.tag_of(profile) == pool._profile_tag  # noqa: SLF001


# ---------------------------------------------------- 从本剧提取（W7 引擎页按钮）


def _fake_extraction(
    monkeypatch: pytest.MonkeyPatch, ctx: SimpleNamespace, *, span: bool = True
) -> list[str]:
    """把「选段 + MDX 分离」换成写一段测试音频；返回调用记录，供断言用了几次。"""
    from dramaclip.engines.tts import auto_voice
    from dramaclip.infra.storage.repos import analysis as analysis_repo
    from dramaclip.infra.storage.repos import episodes as episodes_repo

    calls: list[str] = []
    monkeypatch.setattr(
        episodes_repo,
        "list_by_project",
        lambda _conn, _pid: [
            {"id": "ep1", "source_path": "D:/media/e1.mp4", "status": "done", "episode_number": 1}
        ],
    )
    monkeypatch.setattr(analysis_repo, "get", lambda _conn, _eid: {"speakers": []})
    monkeypatch.setattr(
        auto_voice,
        "pick_best_span",
        lambda _a, _e: (
            (
                {
                    "id": "ep1",
                    "source_path": "D:/media/e1.mp4",
                    "episode_number": 1,
                },
                1.0,
                6.0,
                "S03",
            )
            if span
            else None
        ),
    )

    def _extract(_analysis, _data_dir, _rows):
        calls.append("extract")
        out = ctx.data_dir / "extract" / "ref.wav"
        out.parent.mkdir(parents=True, exist_ok=True)
        _speech_like(out)
        return {"path": str(out), "seconds": 5.0, "cleaned_with": "mdx"}

    monkeypatch.setattr(auto_voice, "extract_auto_voice", _extract)
    return calls


def test_extract_from_project_makes_card_without_binding(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """提取只建卡：名字用角色真名而不是 S03、seed 落在音色库、项目绑定保持空。"""
    project_id = _project(ctx, "长夜")
    projects_repo.update_settings(ctx.conn, project_id, {"speaker.mapping": '{"1|S03": "苏婉清"}'})
    calls = _fake_extraction(monkeypatch, ctx)
    view = voice_api.extract_from_project(ctx, {"project_id": project_id})
    assert calls == ["extract"]
    assert view["name"] == "长夜 · 苏婉清"
    assert "S03" not in view["name"]
    assert view["kind"] == "reference"
    assert view["source"] == "auto"
    assert view["usable"] is True
    assert voice_library.seed_path(ctx.data_dir, str(view["id"])).is_file()
    # 用户没点「设为旁白」之前，项目不该被悄悄绑上卡
    assert profiles_repo.project_voice_id(ctx.conn, project_id) == ""


def test_extract_from_project_reports_why_when_nothing_to_pick(
    ctx: SimpleNamespace, monkeypatch: pytest.MonkeyPatch
) -> None:
    """挑不到台词段：报可行动的原因（先去分析），不是「内部错误」。"""
    project_id = _project(ctx)
    calls = _fake_extraction(monkeypatch, ctx, span=False)
    with pytest.raises(RpcDomainError) as caught:
        voice_api.extract_from_project(ctx, {"project_id": project_id})
    assert caught.value.code == -32326
    assert "分析" in caught.value.message
    assert calls == []  # 没选到段就不该跑分离


def test_extract_from_project_unknown_project(ctx: SimpleNamespace) -> None:
    with pytest.raises(RpcDomainError) as caught:
        voice_api.extract_from_project(ctx, {"project_id": "nope"})
    assert caught.value.code == -32101


# ------------------------------------------------- 项目旁白现状（W7 项目内选择）


def test_project_state_reports_inherited_voice(ctx: SimpleNamespace) -> None:
    """没绑卡不等于没声音：要报出「跟随全局」实际生效的那把嗓子。"""
    project_id = _project(ctx)
    settings_repo.set_value(ctx.conn, "tts.engine", "edge")
    settings_repo.set_value(ctx.conn, "tts.voice.edge", "zh-CN-XiaoxiaoNeural")
    state = voice_api.project_state(ctx, {"project_id": project_id})
    assert state["inherited"] is True
    assert state["voice_profile_id"] == ""
    assert state["usable"] is True
    assert state["effective_voice"] == "zh-CN-XiaoxiaoNeural"
    assert state["problem"] == ""


def test_project_state_surfaces_archived_binding(ctx: SimpleNamespace) -> None:
    """绑的卡被归档：现状里必须带原因，界面才能照抄「出片会报错」，不许显成可用。"""
    project_id = _project(ctx)
    created = voice_api.create(
        ctx,
        {
            "name": "Xiaoxiao",
            "engine": "edge",
            "payload": "zh-CN-XiaoxiaoNeural",
            "kind": "preset.cloud",
        },
    )
    voice_api.bind_project(ctx, {"project_id": project_id, "voice_profile_id": created["id"]})
    voice_api.archive(ctx, {"profile_id": created["id"]})
    state = voice_api.project_state(ctx, {"project_id": project_id})
    assert state["inherited"] is False
    assert state["voice_profile_id"] == created["id"]
    assert state["usable"] is False
    assert "归档" in state["problem"]


def test_project_state_unknown_project(ctx: SimpleNamespace) -> None:
    with pytest.raises(RpcDomainError) as caught:
        voice_api.project_state(ctx, {"project_id": "nope"})
    assert caught.value.code == -32101
