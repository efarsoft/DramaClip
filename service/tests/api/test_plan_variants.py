"""narration.plan_variants / export.submit：规划与渲染拆开后的端到端（确定性数据直种）。"""

from __future__ import annotations

import json
import re
import shutil
import sqlite3
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import analysis as analysis_api
from dramaclip.api import export as export_api
from dramaclip.api import modes as modes_api
from dramaclip.api import narration as narration_api
from dramaclip.api import project as project_api
from dramaclip.engines.analysis.models import AudioFeatures
from dramaclip.engines.narration import (
    angles,
    copywriter,
    overlap,
    pipeline,
    script_driver,
    story_arc,
    style_seed,
    styles,
)
from dramaclip.engines.narration import synthesis as synthesis
from dramaclip.engines.narration.models import (
    NarrationText,
    PlanData,
    TimelineSegment,
)
from dramaclip.engines.semantic.llm_client import LlmQuotaExceeded
from dramaclip.flows import narration as flows_narration
from dramaclip.flows import plan_runner
from dramaclip.flows.job_errors import is_fatal_job_error
from dramaclip.infra import jobs
from dramaclip.infra.storage.repos import analysis as analysis_repo
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import Router, RpcRequest
from tests.conftest import register_job_executor
from tests.llm_stub import patch_client_for
from tests.tts_stub import StubTts, write_audio

# 角度桩轮换的合法母题：sanitize 对每条角度都校验 arc，桩必须像真模型一样按卡选
_ARC_IDS = story_arc.ids()


class Harness:
    def __init__(self, conn: sqlite3.Connection, work_dir: Path, *, data_dir: Path) -> None:
        self.sent: list[dict[str, Any]] = []
        self.executor = ThreadPoolExecutor(max_workers=4)
        register_job_executor(self.executor)
        self.context = SimpleNamespace(
            conn=conn,
            work_dir=work_dir,
            data_dir=data_dir,
            settings={"asr.language": "zh"},
            notifier=Notifier(self.sent.append),
            executor=self.executor,
            job_store=jobs.JobStore(conn),
            cancel_events={},
        )
        self.router = Router()
        analysis_api.register(self.router, self.context)  # type: ignore[arg-type]
        project_api.register(self.router, self.context)  # type: ignore[arg-type]
        narration_api.register(self.router, self.context)  # type: ignore[arg-type]
        export_api.register(self.router, self.context)  # type: ignore[arg-type]

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> Any:
        response = self.router.dispatch(
            RpcRequest(id=method, method=method, params=params or {})
        )
        if response.error is not None:
            raise AssertionError(
                f"{method} RPC 错误: [{response.error.code}] {response.error.message}"
            )
        return response.result

    def wait_job(self, job_id: str, timeout_s: float = 60.0) -> dict[str, Any]:
        deadline = time.time() + timeout_s
        while time.time() < deadline:
            status = self.rpc("analysis.status", {"job_id": job_id})
            if status["status"] in ("completed", "failed", "cancelled"):
                return status
            time.sleep(0.05)
        raise AssertionError("任务超时")


class _ExplodingExecutor:
    def submit(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("pool unavailable")


def _seed_project_with_analysis(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> str:
    """建项目 + 扫描 + 直种确定性分析数据（单集标记 done），返回 project_id。"""
    shutil.copy(sample_video, tmp_path / "ep1.mp4")
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    project = harness.rpc("project.create", {"name": "出片", "source_path": str(tmp_path)})
    harness.rpc("project.scan_episodes", {"project_id": project["id"]})
    project_id = str(project["id"])
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    scenes = [
        {"scene_index": i, "start": float(i), "end": float(i + 0.8), "score": 40 + i * 15}
        for i in range(3)
    ]
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments=json.dumps(
            [
                {"start": 0.2, "end": 0.8, "text": "台词一"},
                {"start": 1.0, "end": 1.6, "text": "台词二"},
            ]
        ),
        scene_data="[]",
        audio_features=AudioFeatures().model_dump_json(),
        conflict_scores=json.dumps(scenes),
        highlights=json.dumps(
            [{"scene_index": 2, "start": 2.0, "end": 2.8, "score": 64, "reason": "冲突"}]
        ),
    )
    episodes_repo.set_status(memory_db, episode_id, "done")
    return project_id


def _done_episodes(conn: sqlite3.Connection, project_id: str) -> list[dict[str, Any]]:
    """与 plan_variants 入口同口径：只取分析完成的集。"""
    return [
        episode
        for episode in episodes_repo.list_by_project(conn, project_id)
        if episode["status"] == "done"
    ]


def _wait_terminal(harness: Harness, job_id: str, timeout_s: float = 10.0) -> dict[str, Any]:
    """等任务进终态并返回最后一行；超时不抛。

    与 `Harness.wait_job` 的分工：那条路等的是成功，超时即 AssertionError("任务超时")，
    会把「卡在 running」这种症状报成一句看不出所以然的话。这里超时原样返回最后一行，
    让断言自己报出它还停在哪个状态。
    """
    deadline = time.time() + timeout_s
    status = harness.rpc("analysis.status", {"job_id": job_id})
    while time.time() < deadline and not jobs.is_terminal(str(status["status"])):
        time.sleep(0.05)
        status = harness.rpc("analysis.status", {"job_id": job_id})
    return status


def test_only_sound_only_modes_skip_tts_group() -> None:
    """分组只决定「谁可与配音并行」，两处代码完全同形，套件里再无第二处看得见这个集合。

    剧情解说在剧本链落地后每段都要配音，留在无 TTS 组等于宣称它没有旁白。
    """
    tts_free = frozenset({"raw_clip"})
    assert tts_free == narration_api._NO_TTS_MODES


def test_every_supported_mode_has_a_chinese_label() -> None:
    """三处九模式镜像必须齐步走：入口清单与中文标签集一分家，队列页就露出英文模式名。

    `narration_api.SUPPORTED_MODES`（入口校验）/ `pipeline.MODE_LABELS`（人读标签）
    是本文件能到的两处；`desktop/src/components/modeMeta.ts` 的 `MODE_INFO` 是第三面
    镜子，service 侧够不着（已在计划里记为 P-3 已知接受项）。
    """
    # 2026-11-12 高光混剪完全清除后，两集合回到严格相等——再出现差集就是漂移
    # （上一次差集里的退役模式从推荐菜单漏出去撞了「模式暂未支持」）。
    assert set(narration_api.SUPPORTED_MODES) == set(pipeline.MODE_LABELS)


_PLANTED_STYLE_ID = "i2-style"
_PLANTED_DIRECTIVES = "只用反问句砸爽点"


class _FakeLlm:
    """口味层选题与语言层成稿共用一个网关替身：按 system 认出是哪一层。"""

    calls: list[tuple[str, str]] = []

    def __init__(self, _config: Any, timeout_s: float = 60.0) -> None:
        self.timeout_s = timeout_s

    def chat_json(self, system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
        _FakeLlm.calls.append((system, user))
        if "风格库" in system:  # styles._SELECT_SYSTEM_PROMPT
            return {"style_id": _PLANTED_STYLE_ID, "reason": "全剧靠反问推进"}
        slots = re.findall(r"^\[([^\]]+)\] 要做的事：", user, flags=re.MULTILINE)
        return {"lines": [{"id": slot, "text": f"{slot} 的解说"} for slot in slots]}




@pytest.mark.parametrize(
    ("mode", "label", "lines"),
    [
        ("full_narration", "全片解说", ("台词一", "台词二")),
        # 交叉解说的旁白段压在下一场景开头，首句台词落在全部区间之外
        ("cross_narration", "交叉解说", ("台词二",)),
    ],
)
def test_pinned_style_survives_a_project_without_transcripts(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    label: str,
    lines: tuple,
) -> None:
    """用户手动钉死风格、全剧却没有转写：风格不能顺手被丢掉，也不能不发一语。

    转写只是 **AI 自选**风格的原料；`resolve_style_id(preferred, genre)` 对着钉死的
    风格 id 什么都不问。整段口味层装配被 `if episode_inputs` 一起跳过时，丢的既是
    用户的选择又是 `_style_log_line` 那句留痕。
    """
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    episode_id = str(episodes_repo.list_by_project(memory_db, project_id)[0]["id"])
    analysis_repo.upsert(
        memory_db,
        episode_id,
        asr_segments="[]",
        scene_data="[]",
        audio_features=AudioFeatures().model_dump_json(),
    )
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    context = harness.context
    context.settings["narration.style_id"] = _PLANTED_STYLE_ID
    # 关风格种子：本用例逐字节断言钉死指令串不被丢，随机声口不应污染判据（同
    # test_motif_formula... 的 off 隔离口径）。
    context.settings["narration.style_seed"] = "off"
    _FakeLlm.calls = []
    patch_client_for(monkeypatch, script_driver, _FakeLlm)
    monkeypatch.setattr(
        styles,
        "_load_builtin",
        lambda: {
            _PLANTED_STYLE_ID: {
                "style_id": _PLANTED_STYLE_ID,
                "name": "反问体",
                "desc": "全程反问推进",
                "directives": _PLANTED_DIRECTIVES,
            }
        },
    )

    settings = dict(context.settings)
    episodes = _done_episodes(memory_db, project_id)
    episode_inputs = flows_narration._inject_run_settings(
        context, settings, episodes, ["dialogue_narration"]
    )
    assert episode_inputs == [], "本用例要的就是没有转写，种子被改则什么都没验"
    assert settings.get("_style_directives") == _PLANTED_DIRECTIVES, "手动钉的风格被丢了"
    assert _FakeLlm.calls == [], "钉死风格无需选题，一次请求都不该发"


def test_assembly_failure_lands_in_jobs_table(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """任务级装配抛（RPC 检查后项目被删是真实路径）：三条可观察后果缺一不可。

    `_inject_run_settings` 在两个 runner 里都位于逐模式 try 之前，而
    `executor.submit` 不挂 done-callback（service_app.py:72/146），抛出没人接就是
    一行永远停在 running 的 jobs + 一个泄漏的 cancel_event——与本仓已中过两次的
    「没有 mark_running 的路径让行永停 pending」同一类。失败要抛得有人接。

    真删项目的用例要卡时序（job_id 已返回、worker 尚未跑），这里以桩代替：
    抛的就是那条 `项目不存在`。
    """
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)

    def boom(*_args: Any, **_kwargs: Any) -> list[dict[str, Any]]:
        raise ValueError("项目不存在: 装配期已被删除")

    # runner 已下沉 flows/plan_runner：按值绑定，桩打在读者身上
    monkeypatch.setattr(plan_runner, "_inject_run_settings", boom)
    job_id = str(harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 1},
    )["job_id"])

    status = _wait_terminal(harness, job_id)
    assert status["status"] == "failed", f"任务停在 {status['status']}，装配失败没人兜底"
    assert status["error"] == "项目不存在: 装配期已被删除"
    assert job_id not in harness.context.cancel_events, "cancel_events 未释放"


def test_outer_handler_failure_also_lands_in_the_log_panel(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """逐变体守卫之外的抛出（此处用 `_effective_settings` 代指）：jobs 行要落 failed，
    日志面板也要有同一条。

    上一条测的是内侧的装配 try（它自带一句 `任务上下文装配失败` 日志）；这条测的是
    最外层。原先它只写 jobs 行就收工——`executor.submit` 不挂 done-callback，抛出到
    这里已经离开 RPC 调用栈，用户界面只在队列里看到一行红，日志面板翻不到任何痕迹，
    事后无从判断是哪种异常。留痕与落库是两条独立的账面，缺一都算没兜住。

    `_effective_settings` 入口（:283）与 worker（:352）各读一次，这里让第二次读炸：
    对应「RPC 时配置还在、跑起来读挂了」的真实形状，也是最外层最常见的入口。
    """
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)

    real = plan_runner._effective_settings
    calls = {"n": 0}

    def flaky(_ctx: Any, _pid: str) -> dict[str, str]:
        calls["n"] += 1
        if calls["n"] == 1:
            return real(harness.context, _pid)  # type: ignore[arg-type]
        raise RuntimeError("项目配置读坏了")

    # 受理期（narration.py 全局名）与运行期（plan_runner）各读一次，两处都要打中
    monkeypatch.setattr(plan_runner, "_effective_settings", flaky)
    monkeypatch.setattr(narration_api, "_effective_settings", flaky)
    job_id = str(harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 1},
    )["job_id"])

    status = _wait_terminal(harness, job_id)
    assert status["status"] == "failed", f"任务停在 {status['status']}，外层异常没人兜底"
    assert status["error"].startswith("规划任务异常终止: RuntimeError")
    logged = [
        str(m["params"]["message"])
        for m in harness.sent
        if m["method"] == "log.append" and m["params"]["level"] == "error"
    ]
    assert any("规划任务异常终止" in line for line in logged), (
        f"异常只进了 jobs 表，日志面板零痕迹：{logged}"
    )
    assert job_id not in harness.context.cancel_events, "cancel_events 未释放"


def test_plan_submit_failure_terminates_job_and_clears_cancel_event(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    """规划线程池拒绝投递时，任务不能停在 pending，取消句柄必须回收。"""
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.executor = _ExplodingExecutor()

    with pytest.raises(RuntimeError, match="pool unavailable"):
        narration_api.plan_variants(
            harness.context,
            {"project_id": project_id, "modes": ["raw_clip"], "k": 1},
        )

    jobs = harness.context.job_store.list_recent(limit=10)
    assert len(jobs) == 1
    assert jobs[0]["status"] == "failed"
    assert "投递失败" in str(jobs[0]["error"])
    assert harness.context.cancel_events == {}


def test_plan_variants_rejects_unknown_episode_scope_before_creating_job(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    """显式取材集不能包含不属于项目的 ID；受理失败时不创建规划作业。"""
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    episode_id = str(_done_episodes(memory_db, project_id)[0]["id"])
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)

    with pytest.raises(AssertionError, match="不属于当前项目"):
        harness.rpc(
            "narration.plan_variants",
            {
                "project_id": project_id,
                "modes": ["raw_clip"],
                "k": 1,
                "episode_ids": [episode_id, "missing-episode"],
            },
        )

    narration_jobs = [
        job for job in harness.context.job_store.list_recent(limit=10)
        if job["type"] == "narration"
    ]
    assert narration_jobs == []
    assert harness.context.cancel_events == {}


def test_plan_variants_filters_episodes_and_persists_explicit_scope(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    """显式选集按规范集序传给 runner，并写入 last_plan_batch 供重进恢复。"""
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    episode_id = str(_done_episodes(memory_db, project_id)[0]["id"])
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    captured: dict[str, Any] = {}

    def capture_tracked(_job_id: str, _fn: Any, *args: Any) -> None:
        captured["args"] = args
        return lambda: None

    harness.context.notifier.tracked = capture_tracked  # type: ignore[method-assign]

    class _CaptureExecutor:
        def submit(self, fn: Any, *args: Any, **kwargs: Any) -> None:
            return None

    harness.context.executor = _CaptureExecutor()

    result = harness.rpc(
        "narration.plan_variants",
        {
            "project_id": project_id,
            "modes": ["raw_clip"],
            "k": 1,
            "episode_ids": [episode_id],
            "raw_options": {
                "target_duration_s": 60,
                "source_mode": "cross",
                "avoid_history": False,
            },
        },
    )

    assert result["batch_id"] == result["job_id"]
    batch = projects_repo.get_settings(memory_db, project_id)["last_plan_batch"]
    assert batch["episode_ids"] == [episode_id]
    assert batch["raw_options"] == {
        "target_duration_s": 60,
        "source_mode": "cross",
        "avoid_history": False,
        "variant_flavor": None,
    }
    # submit(fn, *args)：args = (context, job_id, project_id, episodes, ...)
    runner_episodes = captured["args"][3]
    assert [str(episode["id"]) for episode in runner_episodes] == [episode_id]
    assert captured["args"][10] == batch["raw_options"]


def test_plan_variants_default_scope_persists_null(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    """不传 episode_ids 保持“全部已分析集”的旧语义，批次里用 null 表示。"""
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)

    class _NoRunExecutor:
        def submit(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    harness.context.executor = _NoRunExecutor()
    harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 1},
    )

    batch = projects_repo.get_settings(memory_db, project_id)["last_plan_batch"]
    assert batch["episode_ids"] is None
    assert batch["raw_options"] == {
        "target_duration_s": None,
        "source_mode": "auto",
        "avoid_history": True,
        "variant_flavor": None,
    }


def test_raw_options_reject_invalid_duration_and_source() -> None:
    with pytest.raises(narration_api.RpcDomainError, match="目标时长"):
        narration_api._raw_options_of({"raw_options": {"target_duration_s": 3}})
    with pytest.raises(narration_api.RpcDomainError, match="取材方式"):
        narration_api._raw_options_of({"raw_options": {"source_mode": "ensemble"}})


def test_adopted_raw_spans_ignore_failed_drafts_and_other_modes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def row(status: str, mode: str, start: float) -> dict[str, Any]:
        return {
            "status": status,
            "narration_mode": mode,
            "plan_data": PlanData(
                mode=mode,
                timeline=[
                    TimelineSegment(episode_id="ep1", start=start, end=start + 2, audio="original")
                ],
            ).model_dump(),
        }

    monkeypatch.setattr(
        plan_runner.plans_repo,
        "list_by_project",
        lambda _conn, _project_id: [
            row("ready", "raw_clip", 0.0),
            row("draft", "raw_clip", 10.0),
            row("ready", "cross_narration", 20.0),
        ],
    )

    spans = plan_runner._adopted_raw_spans(SimpleNamespace(conn=object()), "p1")
    assert spans == {"ep1": [(0.0, 2.0)]}


# `_variant_plan` 只有一条 0→1.25s 的段，120s 是一档真集长度。回填的越界判据按
# 这份表算（不查库），所以直接调 `_voice` 的用例不必为 ep1 种集行。
_PLAN_SOURCE_S = {"ep1": 120.0}


def _variant_plan(copy_prefix: str) -> PlanData:
    """同模式同槽位 id、只有文案不同：内容寻址要隔离的东西。"""
    return PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=2.0, audio="ducked", narration_id="full-1"
            )
        ],
        narration_texts=[
            NarrationText(id="full-1", text=f"{copy_prefix}·第一段解说", brief="推进")
        ],
    )


class _TextWritingTts:
    """把文案原样写进音频文件：读内容即知这是谁的音。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def synthesize(self, text: str, _voice: str | None, out_path: Path) -> Path:
        assert text.strip(), "语言层没填上文案"
        self.calls.append(text)
        write_audio(out_path, text.encode("utf-8"))  # 与真引擎同契约：连词界边车一起落
        return out_path


def test_voice_gives_each_variant_its_own_audio(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_voice` 是 plan_variants 唯一的配音出口，它给出的目录让内容寻址照常生效。

    **本用例不是 test_tts_audio_isolation.py 的重复**：那六例守的是 pipeline 层
    （文件名怎么算、缓存怎么判、失败怎么清），本用例守的是 **api 层到 pipeline 的接线**——
    `_voice` 传错目录、传错 models_dir、或者干脆忘了调 synthesize_narration_texts，
    那六例一条都不会红。断言读**文件内容**而不是比路径，理由同上。
    """
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    engine = _TextWritingTts()
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: engine)
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", lambda _p: 1.25)
    settings = dict(harness.context.settings)

    voiced = [
        narration_api._voice(
            harness.context, _variant_plan(prefix), settings, _PLAN_SOURCE_S
        )
        for prefix in ("角度一", "角度二")
    ]

    assert len(engine.calls) == 2, f"两条方案各一次配音，实得 {engine.calls}"
    for plan in voiced:
        text = plan.narration_texts[0]
        assert text.audio_path, "配音后 audio_path 仍是空的"
        content = Path(text.audio_path).read_text(encoding="utf-8")
        assert content == text.text, (
            f"audio_path 指向的不是这条方案自己的音：内容={content!r}，应为={text.text!r}"
        )
    first_path = voiced[0].narration_texts[0].audio_path
    second_path = voiced[1].narration_texts[0].audio_path
    assert first_path != second_path, "文案不同却落在同一路径——内容寻址没生效"


def test_voice_keeps_the_cross_call_cache(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """文案相同的槽位只合成一次：`_voice` 的目录**不得随调用变化**。

    这条用例是"不要给 tts 目录加作业号/变体号/随机数"的唯一自动化守卫。加进去之后
    路径仍然互异（所以上面那条隔离用例照样绿），但 pipeline 的缓存优先
    （docs/service/02 §6、test_tts_audio_isolation.py::test_identical_copy_is_synthesised_once）
    在 api 层就失效了：整组重规划与「重掷此条」都会为**没改过的槽位**再付一次配音。
    """
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    engine = _TextWritingTts()
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: engine)
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", lambda _p: 1.25)
    settings = dict(harness.context.settings)

    first = narration_api._voice(
        harness.context, _variant_plan("同一份文案"), settings, _PLAN_SOURCE_S
    )
    calls_after_first = len(engine.calls)
    second = narration_api._voice(
        harness.context, _variant_plan("同一份文案"), settings, _PLAN_SOURCE_S
    )

    assert calls_after_first == 1
    assert len(engine.calls) == 1, "第二次调用又付了一遍配音：目录随调用变化了"
    assert second.narration_texts[0].audio_path == first.narration_texts[0].audio_path

def _seed_project_with_episodes(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    count: int,
) -> str:
    """建项目 + count 集，每集直种**时间区间互不相交**的分析数据，全部标 done。

    集与集的场景时间刻意错开（第 i 集从 100*i 秒起）：这样「两条角度取不同集」的
    取材重叠恒为 0，用例才不必去猜编排器会挑中哪几段。**注意这与生产形状相反**——
    活库实测十集的场景起点全部从 0.0 开始，集与集的秒轴互相覆盖；错开是为了让
    `overlap` 的读数可预期，跨集秒轴重合那条性质由 `test_casting.py` 与
    `test_cross_episode_arrangement.py` 在引擎层单独钉。
    源文件是同一个 sample_video 复制 count 份——本种子只服务规划路径，不渲染。
    """
    for index in range(1, count + 1):
        import shutil

        shutil.copy(sample_video, tmp_path / f"ep{index}.mp4")
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    project = harness.rpc("project.create", {"name": "多集剧", "source_path": str(tmp_path)})
    harness.rpc("project.scan_episodes", {"project_id": project["id"]})
    project_id = str(project["id"])
    for episode in episodes_repo.list_by_project(memory_db, project_id):
        number = int(episode["episode_number"])
        offset = 100.0 * number
        scenes = [
            {
                "scene_index": i,
                "start": offset + i * 10.0,
                "end": offset + i * 10.0 + 8.0,
                "score": 40 + i * 15,
            }
            for i in range(3)
        ]
        analysis_repo.upsert(
            memory_db,
            str(episode["id"]),
            asr_segments=json.dumps(
                [
                    {
                        "start": offset + 0.2,
                        "end": offset + 3.0,
                        "text": f"第 {number} 集台词一：沈修远抢证据，族长拦他",
                    },
                    {
                        "start": offset + 4.0,
                        "end": offset + 7.0,
                        "text": f"第 {number} 集台词二：沈修远把证据拍在桌上",
                    },
                ]
            ),
            scene_data="[]",
            audio_features=AudioFeatures().model_dump_json(),
            conflict_scores=json.dumps(scenes),
            highlights=json.dumps(
                [
                    {
                        "scene_index": 2,
                        "start": offset + 20.0,
                        "end": offset + 28.0,
                        "score": 64,
                        "reason": "冲突",
                    }
                ]
            ),
        )
        # 种子的秒轴是编的（第 i 集从 100*i 秒起），源文件却是 3s 的 testsrc 替身。
        # 回填守卫拿 episodes.duration 判「窗口还在不在素材里」，所以这里把源长改成
        # 与假时间轴同档：40s 余量既不会让守卫白测（真越界照样红），也不至于把
        # 3s 的谎当成产品事实——那样每个 plan_variants 用例都会先撞上"越过源集末尾"。
        memory_db.execute(
            "UPDATE episodes SET duration = ? WHERE id = ?",
            (offset + 40.0, str(episode["id"])),
        )
        episodes_repo.set_status(memory_db, str(episode["id"]), "done")
    return project_id


def _seed_raw_line_project(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    count: int = 3,
) -> str:
    """纯原片故事线测试种：每集 3 段冲突窗 + 窗内台词（第 N 集第 i 句台词）。

    与 `_seed_project_with_episodes` 的区别：台词区间与冲突窗对齐（窗 k 里正好有
    第 k 句台词），故事线拍点（引文）才能定位到窗；每集冲突峰逐窗递增、逐集递增，
    锚定集与锚定窗可预期。
    """
    for index in range(1, count + 1):
        shutil.copy(sample_video, tmp_path / f"ep{index}.mp4")
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    project = harness.rpc("project.create", {"name": "原片故事线", "source_path": str(tmp_path)})
    harness.rpc("project.scan_episodes", {"project_id": project["id"]})
    project_id = str(project["id"])
    for episode in episodes_repo.list_by_project(memory_db, project_id):
        number = int(episode["episode_number"])
        offset = 100.0 * number
        scenes = [
            {
                "scene_index": i,
                "start": offset + i * 10.0,
                "end": offset + i * 10.0 + 8.0,
                "score": 60 + i * 10 + number,
                "reason": f"第{number}集冲突{i + 1}",
            }
            for i in range(3)
        ]
        asr = [
            {
                "start": offset + i * 10.0 + 0.5,
                "end": offset + i * 10.0 + 7.5,
                "text": f"第{number}集第{i + 1}句台词",
            }
            for i in range(3)
        ]
        analysis_repo.upsert(
            memory_db,
            str(episode["id"]),
            asr_segments=json.dumps(asr, ensure_ascii=False),
            scene_data="[]",
            audio_features=AudioFeatures().model_dump_json(),
            conflict_scores=json.dumps(scenes, ensure_ascii=False),
        )
        memory_db.execute(
            "UPDATE episodes SET duration = ? WHERE id = ?",
            (offset + 40.0, str(episode["id"])),
        )
        episodes_repo.set_status(memory_db, str(episode["id"]), "done")
    return project_id


def _stub_language_and_tts(
    monkeypatch: pytest.MonkeyPatch, llm_calls: list[tuple[str, str]]
) -> None:
    """选题、成稿、配音三处替身：规划路径的端到端用例不该等真 LLM 与真 TTS。"""

    class _Llm:
        def __init__(self, _config: Any, timeout_s: float = 60.0) -> None:
            self.timeout_s = timeout_s

        def chat_json(self, system: str, user: str, temperature: float = 0.3, **_k: Any) -> Any:
            llm_calls.append((system, user))
            if "选题操盘手" in system:  # angles._SYSTEM_PROMPT
                wanted = int(re.search(r"需要 (\d+) 条", user).group(1))  # type: ignore[union-attr]
                # 遵守排除指令：被「重掷此条」排除的角度名不再提出（真模型理应如此，
                # 静态替身必须同样遵守，否则 test_exclude_plan_ids 的第一次尝试就会
                # 触发重试、选题 prompt 计数变成 2）。
                excluded: list[str] = []
                marker = "已存在、不得重复的角度："
                if marker in user:
                    tail = user.split(marker, 1)[1].splitlines()[0]
                    excluded = [n.strip() for n in tail.split("、") if n.strip()]
                # 每条角度给**两集、且各条互不相交**（{1,2} / {3,4} / {5,6}）：
                # ① 每条方案因此真的是跨集（规格 §1），用例才测得到裁决要的东西；
                # ② 互不相交 ⇒ 取材重叠恒为 0，`overlap_max == 0.0` 那条断言才成立；
                # ③ 各条的集组合互不相同 ⇒ 成稿前那道 `_reject_same_episode_sibling`
                #    不会误拦。**这三条一起要求种子至少 2K 集**，故本文件的种子是 6 集。
                names: list[str] = []
                i = 0
                while len(names) < wanted:
                    i += 1
                    candidate = f"角度{i}"
                    if candidate not in excluded:
                        names.append(candidate)
                return {
                    "angles": [
                        {
                            "name": name,
                            "reason": f"第 {2 * idx - 1}、{2 * idx} 集这条线最狠",
                            "hook": f"第 {2 * idx - 1} 集的开场钩子",
                            # 轮换合法母题：sanitize 逐条校验，桩必须像真模型一样按卡选
                            "arc": _ARC_IDS[(idx - 1) % len(_ARC_IDS)],
                            "episode_numbers": [2 * idx - 1, 2 * idx],
                            "spine": {
                                "protagonist": f"第{2 * idx - 1}集主角沈修远",
                                "goal": f"在第{2 * idx - 1}集把证据抢回来",
                                "counterpart": "族长，扣着证据的对手",
                                "transaction": "没有",
                                "turn": "没有",
                                "cliffhanger": "证据到底落在谁手里",
                                "cast": ["沈修远", "族长"],
                                "evidence": [
                                    f"第 {2 * idx - 1} 集台词一",
                                    f"第 {2 * idx - 1} 集台词二",
                                ],
                                "relationships": [
                                    {
                                        "source": "沈修远",
                                        "target": "族长",
                                        "relation": "被夺产的亲子与掌族权的族长",
                                        "debt": "族长扣着证据",
                                        "status": "已经当众翻脸",
                                    }
                                ],
                                "evidence_props": [
                                    {
                                        "prop_id": f"evidence-{idx}",
                                        "name": "证据",
                                        "owner": "族长",
                                        "target": "沈修远",
                                        "first_seen": f"第 {2 * idx - 1} 集抢证据",
                                        "payoff": "未兑现",
                                        "status": "被扣",
                                    }
                                ],
                            },
                        }
                        for idx, name in enumerate(names, start=1)
                    ]
                }
            if "风格库" in system:  # styles._SELECT_SYSTEM_PROMPT
                return {"style_id": "shuanggan", "reason": "全剧靠反问推进"}
            slot_blocks = re.findall(
                r"^\[([^\]]+)\] (?:角色：[^｜\n]+｜)?要做的事：(.*?)(?=^\[|\Z)",
                user,
                flags=re.MULTILINE | re.DOTALL,
            )
            # 桩模型只保证槽位 id 完整、文案含 CTA；收尾句保持短于写稿重试阈值，
            # 避免与被本桩忽略的“长句定向重试”耦合，让调用计数只反映当前被测闸门。
            def _line(slot: str, block: str) -> dict[str, str]:
                body = f"{slot}：沈修远归来揭穿杀局，点击看全集。"
                return {"id": slot, "text": body}

            # 变异三件套（第一梯队①）：桩与真模型同责——收到策略卡就该按
            # 策略名产出不同表达，否则相似度闸门（与真链同款）会多付一次
            # 避重重写、成稿调用计数漂移。
            strategy = re.search(r"【本稿表达策略：(.+?)——", user)
            tag = f"{strategy.group(1)}：" if strategy else ""
            lines_out = [_line(slot, block) for slot, block in slot_blocks]
            if tag:
                for item in lines_out:
                    item["text"] = tag + str(item["text"])
            return {"lines": lines_out}

    patch_client_for(monkeypatch, angles, _Llm)
    patch_client_for(monkeypatch, copywriter, _Llm)
    patch_client_for(monkeypatch, script_driver, _Llm)
    monkeypatch.setattr(synthesis, "create_tts", lambda *a, **k: StubTts())
    monkeypatch.setattr(pipeline.tts_base, "audio_duration_s", lambda _p: 1.25)


_LLM_SETTINGS = {
    "narration.retell_check": "0",  # 桩只覆盖 script_driver 的 LlmClient；retell 走真客户端必须关
    "llm.base_url": "http://llm.test/v1",
    "llm.api_key": "sk-test",
    "llm.model": "test-model",
}


def test_plan_variants_writes_k_plans_without_rendering(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """出口判据本身：阶段③ 只看方案不渲染——K 条方案落库，一条 export 记录都不建。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 3},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    assert result["k"] == 3 and result["batch_id"] == result["job_id"]

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    assert len(plans) == 3
    assert [row["variant_index"] for row in plans] == [1, 2, 3]
    assert [row["angle"] for row in plans] == ["角度1", "角度2", "角度3"]
    assert all(row["angle_reason"] for row in plans)
    assert plans[0]["overlap_max"] is None, "首条没有兄弟，重叠率是「无从比」"
    assert all(row["overlap_max"] == 0.0 for row in plans[1:]), "三集互异取材，重叠应为 0"
    assert len({tuple(row["episode_ids"]) for row in plans}) == 3, "三条角度取的是同一集"

    assert harness.rpc("export.list", {"project_id": project_id}) == [], (
        "规划阶段不得建任何出片记录——那正是 produce 时代的病"
    )
    for row in plans:
        plan = PlanData.model_validate(row["plan_data"])
        assert plan.planner == "llm_script"
        assert plan.template_id == "full_narration"
        assert plan.template_version == 1
        assert plan.template_policy is not None
        assert plan.template_policy["base"] == "full_narration"
        assert plan.template_policy["policy"]["name"] == "full_narration"
        assert all(not text.audio_path for text in plan.narration_texts), (
            "规划不得配音，勾选导出时再合成"
        )
    assert all(row["status"] == "needs_review" for row in plans), (
        "评分尾段未跑（测试不连 LLM）→ 钩子未测，方案停在待复核而非 draft"
    )
    assert all(
        any(d.get("reason_code") == "quality_score_unavailable" for d in row["defects"])
        for row in plans
    ), "评分失败记 score_unavailable（导出守卫 fail-open），不再记 never-scored 的 hook_untested"

    selection_calls = sum(1 for system, _user in calls if "选题操盘手" in system)
    assert selection_calls == 1, f"选题应每模式一次，实得 {selection_calls} 次"


def test_variant_plans_run_on_the_base_engine_with_overridden_briefs(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """变体（0.2.9 C 批）全链：方案行的卡片 id 是变体、引擎身份是基础模式、文案提示词
    吃到变体的槽位 brief；归档后不再受理。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    modes_api.register(harness.router, harness.context)  # type: ignore[arg-type]
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)
    override = "先说清她是谁、她这一集要逃出去"
    created = harness.rpc(
        "modes.template.create",
        {
            "base": "full_narration",
            "label": "全片·人物线",
            "briefs": {"brief.role_identity": override},
        },
    )
    variant_id = str(created["mode"])

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": [variant_id, "full_narration"], "k": 1},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")

    rows = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    by_card = {row["narration_mode"]: row for row in rows}
    assert set(by_card) == {variant_id, "full_narration"}, "基础卡与它的变体各出一批，互不串"
    plan = PlanData.model_validate(by_card[variant_id]["plan_data"])
    base_plan = PlanData.model_validate(by_card["full_narration"]["plan_data"])
    assert plan.mode == base_plan.mode == "full_narration", (
        "引擎身份是基础模式：自检/渲染/导出都按它分流"
    )
    assert plan.template_id == variant_id and base_plan.template_id == "full_narration"
    assert plan.template_policy is not None
    assert plan.template_policy["template_id"] == variant_id
    assert plan.template_policy["prompts"]["brief.role_identity"] == override
    assert any(text.brief == override for text in plan.narration_texts), "变体的覆盖没到槽位"
    assert all(text.brief != override for text in base_plan.narration_texts), "覆盖漏进了基础卡"

    copy_calls = [
        (system, user)
        for system, user in calls
        if "选题操盘手" not in system and "风格库" not in system
    ]
    assert any(f"要做的事：{override}" in user for _system, user in copy_calls), (
        "文案提示词没吃到变体的 brief"
    )
    assert any("\n模式：全片·人物线\n" in user for _system, user in copy_calls), "自称该是变体名"
    assert any("\n模式：全片解说\n" in user for _system, user in copy_calls), "基础卡自称不变"
    batch = projects_repo.get_settings(memory_db, project_id)["last_plan_batch"]
    assert batch["modes"] == [variant_id, "full_narration"], "队列骨架按卡片 id 还原"

    harness.rpc("modes.template.archive", {"mode": variant_id})
    for mode in (variant_id, "t_00000000"):
        response = harness.router.dispatch(
            RpcRequest(
                id=1,
                method="narration.plan_variants",
                params={"project_id": project_id, "modes": [mode]},
            )
        )
        assert response.error is not None, mode
        assert response.error.code == narration_api._ERR_MODE_UNSUPPORTED, mode


def test_one_mode_failure_does_not_kill_other_modes(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """选题失败只带走它自己那个模式的 K 条，其余模式照常出方案。

    记账口径：选题失败按 K 条记，否则界面会把「这个模式的 K 条全没了」
    显示成「这个模式本来就没有方案」。

    **模式对刻意选成一个解说类 + 一个规则类**（`full_narration` + `raw_clip`）：
    这正是 B2/R1 的回归形状——两族不同源（《定案四》），一族在选题上炸了，
    另一族既不该被牵连、也不该被拖去调 LLM。原计划用这一条同时验两件事，
    但没写明，故这里把意图钉进 docstring。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    real_select = angles.select_angles

    def select_except_full(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("mode_label") == "全片解说":
            raise ValueError("选题未产出 3 条合格角度：网关 502")
        return real_select(*args, **kwargs)

    monkeypatch.setattr(angles, "select_angles", select_except_full)

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration", "raw_clip"], "k": 3},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "failed", status
    error = str(status["error"])
    assert error.count("全片解说") == 3, f"选题失败应按 K 条记账，实得：{error}"
    assert "纯原片剪辑" not in error, f"规则类被解说类的选题失败牵连了：{error}"

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    assert {row["narration_mode"] for row in plans} == {"raw_clip"}, "另一个模式被牵连了"
    assert len(plans) == 3
    assert all(row["angle"] for row in plans), "统一选题后规则类也有角度名"


def test_rejected_angle_does_not_pay_for_copy(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R7：同一组取材集的两条角度，其重叠闸门必须排在**成稿之前**，否则被拦的白付一次 LLM。

    可判定性是证明出来的、不是猜的：`_plan_one` 的非剧本分支里，角度只进
    `copywriter` 的 `angle_block`，**不进 `build_plan`**——
    `build_plan(mode, scenes, highlights, material, settings)`
    五个入参没有一个来自角度名或理由，而 `scenes`/`material` 都由 `_casting_for`
    从 `variant.episode_numbers` 确定性装配。故时间轴是 `(mode, 取材集组合)` 的纯函数，
    同一组集 ⇒ 同一条时间轴 ⇒ Jaccard = 1.0，成稿前就该判得出来。

    成稿调用数按 copywriter 的 system prompt 认（`_STRUCTURE_PROMPT` 首句是
    「你是短剧推广解说编剧」），与选题（「选题操盘手」）、口味层（「风格库」）三者互不混淆。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    # 三条角度全指向第 1 集：与 test_overlapping_angle_is_dropped_not_stored 同一夹具，
    # 但这条用例量的是**成稿次数**，不是错误文案
    monkeypatch.setattr(
        angles,
        "select_angles",
        lambda *a, **k: [
            angles.AngleBrief(
                name=f"角度{i}", reason=f"理由{i}", hook=f"钩子{i}", episode_numbers=[1]
            )
            for i in (1, 2, 3)
        ],
    )

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 3},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "failed", status
    copy_calls = sum(1 for system, _user in calls if "解说编剧" in system)
    assert copy_calls == 1, (
        f"被拦的两条角度仍各付了一次成稿，实得 {copy_calls} 次（应为 1）——"
        "闸门排在成稿之后，那笔钱在库里也无从重算"
    )


def test_unknown_episode_in_a_brief_fails_only_that_variant(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_casting_for` 的缺号分支：点名集不在已完成集里就抛，绝不悄悄换一集顶上。

    这条用例是 Task 6 Step 10 变异 #10 的唯一守卫。没有它，把 `_casting_for` 的
    raise 改成"只用点得到的那几集"（或退回 `episodes[0]`）全套照绿——而那正是
    「K 条其实是同一部片切 K 次」的根源之一（每条角度都被悄悄换成同一批集）。
    **跨集之后这条分支的语义从"换一集"变成"少一集"**，两种都禁止：一次点名**全部**
    缺号再抛，运维才知道要补哪几集，而不是补完一集再炸一集。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    monkeypatch.setattr(
        angles,
        "select_angles",
        lambda *a, **k: [
            angles.AngleBrief(
                name="角度1", reason="理由1", hook="钩子1", episode_numbers=[1]
            ),
            angles.AngleBrief(
                name="角度2", reason="理由2", hook="钩子2", episode_numbers=[99]
            ),
        ],
    )

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 2},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "failed", status
    error = str(status["error"])
    assert "全片解说·角度2:" in error and "不在已完成分析的集里" in error, error
    assert "全片解说·角度1:" not in error, f"兄弟变体被牵连了：{error}"
    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    assert [row["angle"] for row in plans] == ["角度1"], "只有点名越界那条不该落库"


def test_named_episode_without_an_analysis_row_fails_only_that_variant(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """角度点名的集**没有 `episode_analysis` 行**：抛，点名到集号，不牵连兄弟（Step 10 #10b）。

    生产上这一支被 `angles._sanitize` 挡在前面（它的 `known_numbers` 取自 `episode_inputs`，
    而没有分析行的集进不了 `episode_inputs`——`_collect_episode_inputs` 对 `record is None`
    直接 `continue`）。**所以本用例桩掉选题**，验的是 `_casting_for` 自己那一层：两层守卫
    不能只留一层，否则哪天放宽 `_sanitize`（例如允许点名"分析失败的集"以便界面解释原因），
    `_plan_one` 就会拿不到素材、在编排器里出一个空时间轴，报出来的却是"没有可用素材"——
    看不出真因是缺分析行，而规格 §3.3.1 要求的是**点名到集号**的响亮失败。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    ep2 = str(
        next(
            episode["id"]
            for episode in episodes_repo.list_by_project(memory_db, project_id)
            if int(episode["episode_number"]) == 2
        )
    )
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)
    monkeypatch.setattr(
        angles,
        "select_angles",
        lambda *a, **k: [
            angles.AngleBrief(name="角度1", reason="理由1", hook="钩子1", episode_numbers=[1]),
            angles.AngleBrief(name="角度2", reason="理由2", hook="钩子2", episode_numbers=[2]),
        ],
    )

    real_get = analysis_repo.get

    def get_without_episode_2(conn: sqlite3.Connection, episode_id: str) -> Any:
        """只让第 2 集的分析行消失：其余集照常，兄弟变体才有机会证明自己没被牵连。"""
        return None if episode_id == ep2 else real_get(conn, episode_id)

    monkeypatch.setattr(analysis_repo, "get", get_without_episode_2)

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 2},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "failed", status
    error = str(status["error"])
    assert "全片解说·角度2:" in error and "第 2 集分析记录缺失" in error, error
    assert "全片解说·角度1:" not in error, f"兄弟变体被牵连了：{error}"
    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    assert [row["angle"] for row in plans] == ["角度1"], "只有缺分析行那条不该落库"


def test_episode_ids_come_from_the_timeline_not_the_brief(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """落库的 `episode_ids` 从**建好的时间轴**反推，不抄角度点名的那份（Step 10 #16）。

    卡片四要素之一是「取材集区间」（规格 §4.3），而它的数据源就是这一列。抄点名会把
    一集**一帧都没出现**的集列上去——规格 §9.5 的假文案类，且肉眼查不出来
    （成片看着正常，卡片上多写了一集）。

    夹具是"第 2 集分析过但一个冲突场景都没出"；**生产上不必这么构造**：活库实测
    `intro_narration` 一手点了 4 集 `[2,5,6,9]`、时间轴上只出现 2 集（ep2、ep5），
    因为 `_fit_duration` 按播出序填充、270s 的预算在 ep5 就用完了（Task 3c Step 8 的实测表）。
    同一个口径 `script_driver.script_dialogue_plan` 早就在用（它的 `used_ids` 逐字是
    `sorted({seg.episode_id for seg in plan.timeline})`，`script_driver.py:113`）。

    顺带钉住允许级降级的留痕（规格 §3.3）：取不到某一集的画面不是失败，但必须说一声。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    number_to_id = {
        int(episode["episode_number"]): str(episode["id"])
        for episode in episodes_repo.list_by_project(memory_db, project_id)
    }
    # 第 2 集：分析行在、冲突场景表为空（analysis_repo.upsert 是整行覆盖，故原地重种一次）
    analysis_repo.upsert(
        memory_db,
        number_to_id[2],
        asr_segments=json.dumps([{"start": 200.2, "end": 203.0, "text": "第二集台词"}]),
        scene_data="[]",
        audio_features=AudioFeatures().model_dump_json(),
        conflict_scores="[]",
        highlights="[]",
    )
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)
    monkeypatch.setattr(
        angles,
        "select_angles",
        lambda *a, **k: [
            angles.AngleBrief(
                name="角度1", reason="理由1", hook="钩子1", episode_numbers=[1, 2]
            )
        ],
    )

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 1},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    assert len(plans) == 1
    timeline = PlanData.model_validate(plans[0]["plan_data"]).timeline
    assert {segment.episode_id for segment in timeline} == {number_to_id[1]}, (
        "夹具前提塌了：第 2 集没有冲突场景，时间轴上不该出现它"
    )
    assert plans[0]["episode_ids"] == [number_to_id[1]], (
        f"episode_ids 抄了角度点名的两集，卡片会列一集没出现的集：{plans[0]['episode_ids']}"
    )
    logged = [str(item) for item in harness.sent]
    assert any("第 2 集没有冲突场景" in item for item in logged), (
        f"取不到某一集的画面却没留痕（规格 §3.3）：{harness.sent}"
    )


def test_high_overlap_is_warned_but_plan_kept(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """成稿后量出的高重叠不再吞方案：警告留痕，两条都继续成稿落库。

    取材集互异、画面却几乎重合时，旧实现在 copywriter 前 raise 省文案钱；规划/
    手动审查口径改为保留候选，由卡面 overlap_max 与警告提示让人比较取舍。自动
    导出层的 skipped_duplicate 成本软闸是独立后项，不在本用例范围。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    monkeypatch.setattr(overlap, "overlap", lambda _left, _right: 0.9)
    # 隔离变异三件套的相似度闸门（桩文案同文会多付一次避重重写）。
    monkeypatch.setattr(
        plan_runner.diversity, "too_similar", lambda *_a, **_k: False
    )
    monkeypatch.setattr(
        angles,
        "select_angles",
        lambda *a, **k: [
            angles.AngleBrief(
                name=f"角度{i}", reason=f"理由{i}", hook=f"钩子{i}", episode_numbers=[i]
            )
            for i in (1, 2)
        ],
    )

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 2},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    assert sorted(str(row["angle"]) for row in plans) == ["角度1", "角度2"], (
        "高重叠方案不应再被吞掉：两条都要落库"
    )
    second = next(row for row in plans if row["angle"] == "角度2")
    assert float(second["overlap_max"]) == pytest.approx(0.9), (
        "保留的方案仍要如实落库最高重叠率"
    )

    copy_calls = sum(1 for system, _user in calls if "解说编剧" in system)
    assert copy_calls == 2, "保留的第二条会继续走完文案生成（规划层不再为重叠提前省这笔）"

    warnings = [
        str(m["params"]["message"])
        for m in harness.sent
        if m["method"] == "log.append" and m["params"]["level"] == "warning"
    ]
    assert any("重叠 90%" in line and "保留" in line for line in warnings), warnings


def test_overlapping_angle_is_dropped_not_stored(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """同一取材集在花成稿钱前的意图去重（R7）：不落库、点名撞了谁。

    这是选题层按「同模式 + 同一组取材集必然同片」的确定性跳过，与成稿后按真实
    Jaccard 度量、已改为警告保留的高重叠提示（_warn_high_overlap）不是同一道闸；
    剧本驱动与带故事线的零文案模式在该意图闸里已豁免。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    # 三条角度全指向第 1 集：取材必然完全相同，后两条该被重叠度量拦下
    monkeypatch.setattr(
        angles,
        "select_angles",
        lambda *a, **k: [
            angles.AngleBrief(
                name=f"角度{i}", reason=f"理由{i}", hook=f"钩子{i}", episode_numbers=[1]
            )
            for i in (1, 2, 3)
        ],
    )

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 3},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "failed", status
    error = str(status["error"])
    assert "全片解说·角度2:" in error and "重叠" in error and "100%" in error, error
    assert "全片解说·角度3:" in error, f"第三条也该被拦（它与首条同样取材）：{error}"
    # 断言用「标签+冒号」而不是裸角度名：失败串是 "全片解说·角度2: 取材与「角度1」重叠 100%…"，
    # 里面**必然**出现"角度1"（它点的是撞了谁）。裸名断言会假红。
    assert "全片解说·角度1:" not in error, f"首条不该被拦：{error}"

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    assert [row["angle"] for row in plans] == ["角度1"], "被拦的角度不该落库"


def test_exclude_plan_ids_reaches_the_selection_prompt(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """重掷此条：被排除方案的角度名必须进选题 prompt，否则模型会再提同一个卖点。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    first = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 1},
    )
    _wait_terminal(harness, str(first["job_id"]))
    plans = plans_repo.list_by_batch(memory_db, project_id, str(first["batch_id"]))
    assert len(plans) == 1

    calls.clear()
    reroll = harness.rpc(
        "narration.plan_variants",
        {
            "project_id": project_id,
            "modes": ["full_narration"],
            "k": 1,
            "exclude_plan_ids": [plans[0]["id"]],
        },
    )
    _wait_terminal(harness, str(reroll["job_id"]))
    selection_prompts = [user for system, user in calls if "选题操盘手" in system]
    assert len(selection_prompts) == 1
    assert f"不得重复的角度：{plans[0]['angle']}" in selection_prompts[0]
    assert reroll["batch_id"] != first["batch_id"], "重掷是新 batch"
    assert len(plans_repo.list_by_project(memory_db, project_id)) == 2, (
        "方案行只追加、永不覆写：export_jobs.narration_plan_id 必须始终指向当初渲染的那一行"
    )


def test_k_defaults_to_the_settings_value(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """不传 k 时读 narration.variants_per_mode；RPC 回显实际用的 K，界面才不必自己猜。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings["narration.variants_per_mode"] = "2"
    result = harness.rpc(
        "narration.plan_variants", {"project_id": project_id, "modes": ["raw_clip"]}
    )
    _wait_terminal(harness, str(result["job_id"]))
    assert result["k"] == 2


def test_project_override_beats_the_global_default(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """projects.settings 的第一个消费端（docs/service/01 §6 的已知限制在此关掉）。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings["narration.variants_per_mode"] = "3"
    harness.rpc(
        "project.update_settings",
        {"project_id": project_id, "settings": {"narration.variants_per_mode": 1}},
    )
    result = harness.rpc(
        "narration.plan_variants", {"project_id": project_id, "modes": ["raw_clip"]}
    )
    _wait_terminal(harness, str(result["job_id"]))
    assert result["k"] == 1, "项目级覆盖没生效，或 JSON 里的 int 没被转成 str"


@pytest.mark.parametrize("k", [0, -1, 9])
def test_k_out_of_range_is_rejected_at_the_rpc_boundary(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path, k: int
) -> None:
    """K 越界必须在派发作业之前拦下：进了作业就只是一条 failed 行，界面拿不到错误码。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="narration.plan_variants",
            params={"project_id": project_id, "modes": ["raw_clip"], "k": k},
        )
    )
    assert response.error is not None and response.error.code == -32303, response


@pytest.mark.parametrize(
    "evidence",
    [
        {"mode": "bogus"},
        {"threshold": 0.1},
        {"threshold": "abc"},
        {"min_quotes": 9},
        {"min_quotes": "x"},
        "not-an-object",
    ],
)
def test_invalid_evidence_override_rejected_before_job_dispatch(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    evidence: object,
) -> None:
    """证据档位/阈值/句数非法时在派发作业前拒绝（-32312），不留下一条 failed 作业。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="narration.plan_variants",
            params={
                "project_id": project_id,
                "modes": ["raw_clip"],
                "k": 1,
                "evidence": evidence,
            },
        )
    )
    assert response.error is not None and response.error.code == -32312, response


def test_unknown_excluded_plan_is_rejected_at_the_rpc_boundary(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="narration.plan_variants",
            params={
                "project_id": project_id,
                "modes": ["raw_clip"],
                "k": 1,
                "exclude_plan_ids": ["不存在的方案"],
            },
        )
    )
    assert response.error is not None and response.error.code == -32304, response


def test_empty_modes_is_rejected(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    response = harness.router.dispatch(
        RpcRequest(
            id=1,
            method="narration.plan_variants",
            params={"project_id": project_id, "modes": []},
        )
    )
    assert response.error is not None and response.error.code == -32302, response


def test_plan_variants_cancel_releases_the_event(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """作业被取消：cancel_events 必须释放，且已产出的方案行留着（规划成果不因取消而回滚）。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    real_plan = plan_runner._plan_one

    def plan_then_cancel(*args: Any, **kwargs: Any) -> Any:
        """编完第一条就取消：规划阶段不再走配音。"""
        planned = real_plan(*args, **kwargs)
        for event in harness.context.cancel_events.values():
            event.set()
        return planned

    monkeypatch.setattr(plan_runner, "_plan_one", plan_then_cancel)
    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 3},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "cancelled", status
    assert str(result["job_id"]) not in harness.context.cancel_events, "cancel_events 未释放"


def test_cancel_during_variant_gap_ends_the_job_at_once(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """取消落在变体间隔里：等待立刻醒，任务当场收尾，不等间隔走完。

    间隔此前是 time.sleep——取消要等它睡完才生效；现在是 cancel_event.wait。
    """
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)
    # 测试默认把间隔归零（conftest）；这里调大，才测得出「取消能打断等待」
    monkeypatch.setattr(plan_runner, "_VARIANT_GAP_S", 30.0)
    real_plan = plan_runner._plan_one

    def plan_then_cancel(*args: Any, **kwargs: Any) -> Any:
        planned = real_plan(*args, **kwargs)
        for event in harness.context.cancel_events.values():
            event.set()
        return planned

    monkeypatch.setattr(plan_runner, "_plan_one", plan_then_cancel)
    started = time.monotonic()
    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 3},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "cancelled", status
    assert time.monotonic() - started < 8.0, "30 秒的间隔不该被走完"

def test_get_plan_returns_row_and_cost(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """模式选 intro：正文段 + 片尾 CTA 槽，段数与槽位数不等，tts_calls 才有鉴别力。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["intro_narration"], "k": 1},
    )
    _wait_terminal(harness, str(result["job_id"]))
    plan_id = str(plans_repo.list_by_batch(memory_db, project_id, result["batch_id"])[0]["id"])

    detail = harness.rpc("narration.get_plan", {"plan_id": plan_id})
    assert detail["plan"]["id"] == plan_id
    assert detail["plan"]["angle"] == "角度1"
    plan = PlanData.model_validate(detail["plan"]["plan_data"])
    # 正片段经哑段过滤（2026-10-27 审计）：种子 6 场景里 4 个与台词无交集被滤掉
    assert len(plan.timeline) == 3 and len(plan.narration_texts) == 2
    assert detail["cost"] == {"copy_llm_calls": 1, "tts_calls": 2}


def test_get_plan_of_a_silent_mode_costs_no_llm_call(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    """raw_clip 无旁白槽位：成稿 0 次，成本卡不得虚报。"""
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    row = plans_repo.create(
        memory_db, project_id, "raw_clip", ["ep1"],
        PlanData(mode="raw_clip", timeline=[]).model_dump(),
    )
    detail = harness.rpc("narration.get_plan", {"plan_id": str(row["id"])})
    assert detail["cost"] == {"copy_llm_calls": 0, "tts_calls": 0}


def test_get_plan_exposes_the_episodes_a_plan_spans(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """episode_ids 与时间轴逐字相等；两集方案仍是一次成稿往返。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 1},
    )
    _wait_terminal(harness, str(result["job_id"]))
    plan_id = str(plans_repo.list_by_batch(memory_db, project_id, result["batch_id"])[0]["id"])

    detail = harness.rpc("narration.get_plan", {"plan_id": plan_id})
    plan = PlanData.model_validate(detail["plan"]["plan_data"])
    spans: dict[str, list[tuple[float, float]]] = {}
    for segment in plan.timeline:
        spans.setdefault(segment.episode_id, []).append((segment.start, segment.end))

    assert len(spans) == 2, f"夹具前提塌了：只取到 {sorted(spans)}"
    assert len(plan.narration_texts) == 6
    assert detail["plan"]["episode_ids"] == sorted(spans)
    assert sum(len(v) for v in spans.values()) == len(plan.timeline)
    assert detail["cost"] == {"copy_llm_calls": 1, "tts_calls": 6}


def test_get_plan_unknown_id_raises(
    memory_db: sqlite3.Connection, tmp_path: Path, sample_video: Path
) -> None:
    _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    response = harness.router.dispatch(
        RpcRequest(id=1, method="narration.get_plan", params={"plan_id": "不存在"})
    )
    assert response.error is not None and response.error.code == -32304, response


def test_list_plans_can_filter_by_batch(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """给了 batch_id 只回那一组；不给回项目全部。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    first = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 2},
    )
    _wait_terminal(harness, str(first["job_id"]))
    second = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 2},
    )
    _wait_terminal(harness, str(second["job_id"]))

    assert len(harness.rpc("narration.list_plans", {"project_id": project_id})) == 4
    assert len(
        harness.rpc(
            "narration.list_plans",
            {"project_id": project_id, "batch_id": first["batch_id"]},
        )
    ) == 2


def test_zero_copy_modes_deterministically_anchor_episodes(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """零文案模式（raw_clip 等）不付选题往返：按集冲突峰确定性锚定，互异且无母题。

    2026-10-20 逐一核对：raw_clip 没有文案面，角度/母题/钩子
    对成片零影响——为它们付 LLM 选题往返是「付钱不收货」。互异轴=锚定集（峰值
    降序），K 封顶于集数；母题恒空（方案卡不出紫标，不再许空头承诺）。
    """
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    project = harness.rpc("project.create", {"name": "锚定取材", "source_path": str(tmp_path)})
    for n in (1, 2, 3):
        shutil.copy(sample_video, tmp_path / f"ep{n}.mp4")
    harness.rpc("project.scan_episodes", {"project_id": project["id"]})
    project_id = str(project["id"])
    peaks = {1: 70, 2: 95, 3: 55}
    for episode in episodes_repo.list_by_project(memory_db, project_id):
        number = int(episode["episode_number"])
        scenes = [
            {"scene_index": i, "start": float(i), "end": float(i + 0.8),
             "score": min(100, peaks[number] - i * 10)}
            for i in range(3)
        ]
        analysis_repo.upsert(
            memory_db,
            str(episode["id"]),
            asr_segments=json.dumps(
                [{"start": 0.2, "end": 0.8, "text": f"第{number}集台词"}]
            ),
            scene_data="[]",
            audio_features=AudioFeatures().model_dump_json(),
            conflict_scores=json.dumps(scenes),
        )
        episodes_repo.set_status(memory_db, str(episode["id"]), "done")

    angle_calls: list[str] = []

    class _RecordingAngles:
        """选线替身恒回空 → 断言回落链；同时记录 system 供层级断言。"""

        def __init__(self, _config: Any, timeout_s: float = 60.0) -> None:
            pass

        def chat_json(
            self, system: str, _user: str, temperature: float = 0.3, **_k: Any
        ) -> dict[str, Any]:
            angle_calls.append(system)
            return {"angles": []}

    harness.context.settings.update(_LLM_SETTINGS)
    patch_client_for(monkeypatch, angles, _RecordingAngles)

    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 2},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    assert angle_calls, "零文案模式仍要选线（故事线），只是提示词瘦身"
    assert any("故事线" in s and "beats" in s for s in angle_calls), (
        "选线提示词应为零文案专用版：要求交出一条逐句接地的故事线（beats/climax/ending）"
    )
    assert not any("叙事母题" in s for s in angle_calls), (
        "母题菜单不进零文案选题——结构卡无处落地，付了也不收货"
    )

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["batch_id"]))
    names = [row["angle"] for row in plans]
    assert names == ["纯原片剪辑·锚定第2集", "纯原片剪辑·锚定第1集"], (
        f"按集冲突峰降序锚定（EP2=95 分最前），实得 {names}"
    )
    id_by_number = {
        int(e["episode_number"]): str(e["id"])
        for e in episodes_repo.list_by_project(memory_db, project_id)
    }
    for row in plans:
        plan = PlanData.model_validate(row["plan_data"])
        assert plan.arc == "", "零文案模式不出母题紫标（无叙事可标注）"
        assert row["status"] == "ready", "确定性取材的方案应可直接出片"
        anchor = int(row["angle"].rsplit("第", 1)[1].rstrip("集"))
        assert plan.timeline, "锚定集的冲突窗应产出非空时间轴"
        assert plan.storyline is not None, "确定性兜底也要拼故事线（拍点/爆点/结尾）"
        assert plan.storyline.climax is not None and plan.storyline.climax.episode == anchor
        assert plan.storyline.windows, "线内取场窗口应回填，供方案卡摘要"
        anchor_episode = id_by_number[anchor]
        assert anchor_episode in {seg.episode_id for seg in plan.timeline}, (
            f"时间轴必须包含锚定集（EP{anchor}）的爆点窗"
        )
        ep_ids = {seg.episode_id for seg in plan.timeline}
        if anchor == 1:
            assert anchor_episode in ep_ids
            assert len(ep_ids) >= 2, (
                "第 1 集没有上一集可埋线：确定性故事线改用下一集（EP2）凑跨集"
            )
        else:
            assert id_by_number[anchor - 1] in ep_ids, (
                f"EP{anchor} 的确定性故事线应带上一集（EP{anchor - 1}）的埋线"
            )


def test_motif_formula_and_genre_directives_never_coexist(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """复审补的优先级规则（2026-10-20）：auto+母题 → 题材节拍指令清空、配方独占
    文风；人工显式选风格 → directives 保留、配方让位——两套节拍永不同场，
    且任务级设置在方案结束后必须恢复。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    # 风格种子与本测试的节拍互斥判据正交，关掉以隔离原行为（种子存活另测）
    harness.context.settings["narration.style_seed"] = "off"
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    captured: list[str] = []
    real_write = copywriter.write_plan_copy

    def _capture_write(plan, material, settings, **kwargs):
        captured.append(settings.get("_style_directives") or "")
        return real_write(plan, material, settings, **kwargs)

    monkeypatch.setattr(copywriter, "write_plan_copy", _capture_write)

    # auto：母题配方独占文风
    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 1},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    assert captured == [""], "auto+母题：题材节拍指令必须清空（配方独占文风）"
    copy_users = [user for _system, user in calls if "槽位" in user or "情绪配方" in user]
    assert any("情绪配方" in user for user in copy_users), "配方应随角度块注入"
    assert not any("解说风格要求" in user for user in copy_users), (
        "auto 下题材节拍指令不得与配方同场"
    )

    # 人工显式选风格：directives 保留（人工优先），配方让位
    harness.context.settings["narration.style_id"] = "suspense"
    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 1},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    assert "悬疑" in captured[-1], "人工风格指令必须保留"
    manual_users = [user for _system, user in calls if "解说风格要求" in user]
    assert manual_users and not any("情绪配方" in user for user in manual_users), (
        "人工风格在场时母题情绪配方必须让位（结构卡保留）"
    )
    assert "母题结构" in manual_users[-1], "结构卡不受人工风格影响"

    # 风格种子（2026-12-01）：auto+母题配方场合种子必须存活——配方管节拍、
    # 种子管声口，互不争权；存活才有「同剧不同人」的差异化（auto 大盘）。
    # 回到 auto（清掉第二阶段的手动风格），种子默认随机。
    harness.context.settings.pop("narration.style_seed", None)
    harness.context.settings["narration.style_id"] = "auto"
    result = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["full_narration"], "k": 1},
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    assert captured[-1].startswith("风格种子（"), (
        "配方场合种子必须存活（清掉的只是题材节拍指令，不是声口差异化）"
    )
    seed_users = [user for _system, user in calls if "风格种子" in user]
    assert seed_users, "种子必须随指令串落到出稿提示词里"
    # 声口名落 plan_data（方案卡徽标的数据源）；id 只留 trace，展示名随方案走
    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["job_id"]))
    assert plans, "批内应有落库方案"
    # 出参的 plan_data 已是解析后的 dict（_loads_or 口径），不是 JSON 串
    seeds = {
        (p["plan_data"].get("style_seed") or "") if isinstance(p["plan_data"], dict)
        else json.loads(str(p["plan_data"])).get("style_seed") or ""
        for p in plans
    }
    assert "" not in seeds, f"配方场合每条方案的声口徽标都必须有值：{seeds}"
    assert seeds <= set(style_seed.SEED_NAMES.values()), f"声口名必须出自抽样空间：{seeds}"


def test_plan_variants_rejects_unknown_promo_task(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    with pytest.raises(AssertionError, match="交付物形态暂未支持"):
        harness.rpc(
            "narration.plan_variants",
            {
                "project_id": project_id,
                "modes": ["full_narration"],
                "k": 1,
                "promo_task": "sixty_seconds",
            },
        )


def test_plan_variants_persists_promo_task_without_duration(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一剧三版：任务随批次落库、进 prompt，但不带任何秒数目标。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    result = harness.rpc(
        "narration.plan_variants",
        {
            "project_id": project_id,
            "modes": ["full_narration"],
            "k": 1,
            "promo_task": "retain",
        },
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["job_id"]))
    assert plans, "批内应有落库方案"
    plan_data = plans[0]["plan_data"]
    data = plan_data if isinstance(plan_data, dict) else json.loads(str(plan_data))
    assert data.get("promo_task") == "retain"

    users = [user for _system, user in calls]
    assert any("【本片形态·二创回顾】" in user for user in users), "形态未进选题/成稿 prompt"
    assert all("60 秒" not in user and "3–5 分钟" not in user for user in users), (
        "叙事任务不得夹带时长档：时长让位故事"
    )


def test_plan_variants_multi_task_yields_one_batch_per_task(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """形态多选：投流切片+二创回顾 各出 1 条，同批落库，每条方案只带自己的形态。"""
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []
    _stub_language_and_tts(monkeypatch, calls)

    result = harness.rpc(
        "narration.plan_variants",
        {
            "project_id": project_id,
            "modes": ["full_narration"],
            "k": 1,
            "promo_tasks": ["pull_new", "retain"],
        },
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["job_id"]))
    tasks = []
    for row in plans:
        data = row["plan_data"]
        payload = data if isinstance(data, dict) else json.loads(str(data))
        tasks.append(payload.get("promo_task"))
    assert tasks == ["pull_new", "retain"], f"每个目标各出一条且按点击顺序：{tasks}"

    users = [user for _system, user in calls]
    assert any("【本片形态·投流切片】" in user for user in users)
    assert any("【本片形态·二创回顾】" in user for user in users)


def test_plan_variants_rejects_unknown_task_in_list(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    project_id = _seed_project_with_episodes(memory_db, tmp_path, sample_video, 6)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    with pytest.raises(AssertionError, match="交付物形态暂未支持"):
        harness.rpc(
            "narration.plan_variants",
            {
                "project_id": project_id,
                "modes": ["full_narration"],
                "k": 1,
                "promo_tasks": ["pull_new", "sixty_seconds"],
            },
        )


def test_zero_copy_mode_follows_the_task_axis(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
) -> None:
    """纯原片剪辑 2026-12-23 接回形态轴：多选形态各出一条，按形态剪出不同的片。"""
    project_id = _seed_raw_line_project(memory_db, tmp_path, sample_video, 3)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    id_by_number = {
        int(e["episode_number"]): str(e["id"])
        for e in episodes_repo.list_by_project(memory_db, project_id)
    }

    result = harness.rpc(
        "narration.plan_variants",
        {
            "project_id": project_id,
            "modes": ["raw_clip"],
            "k": 1,
            "promo_tasks": ["pull_new", "retain"],
        },
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")

    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["job_id"]))
    assert len(plans) == 2, f"纯原片按形态各出一条：{len(plans)}"
    data = [PlanData.model_validate(row["plan_data"]) for row in plans]
    assert [item.promo_task for item in data] == ["pull_new", "retain"]
    pull, retain = data
    for item in data:
        assert item.storyline is not None and item.storyline.windows, (
            "每种形态都应带线内取场窗口"
        )
    climax_window = next(w for w in pull.storyline.windows if w.role == "climax")
    assert pull.timeline, "投流切片应产出非空时间轴"
    assert pull.timeline[0].episode_id == id_by_number[climax_window.episode], (
        "投流切片 climax 前置开场（hook-first）"
    )
    assert abs(pull.timeline[0].start - climax_window.start) <= 1.0
    assert [(s.episode_id, round(s.start, 1)) for s in pull.timeline] != [
        (s.episode_id, round(s.start, 1)) for s in retain.timeline
    ], "两种形态不能剪出逐段相同的片"



def test_zero_copy_storyline_flows_from_angles_to_plan(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """选题交出的故事线（beats/climax/ending）一路落到方案：逐句接地 → 线内选窗 → 卡面窗口。"""
    project_id = _seed_raw_line_project(memory_db, tmp_path, sample_video, 3)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []

    class _LineLlm:
        def __init__(self, *_a: Any, timeout_s: float = 60.0) -> None:
            self.timeout_s = timeout_s

        def chat_json(
            self, system: str, user: str, temperature: float = 0.3, **_k: Any
        ) -> dict[str, Any]:
            calls.append((system, user))
            return {
                "angles": [
                    {
                        "name": "药方调包",
                        "reason": "调包线从第一集铺到第二集",
                        "episode_numbers": [1, 2],
                        "beats": [
                            {"episode": 1, "quote": "第1集第1句台词"},
                            {"episode": 1, "quote": "第1集第2句台词"},
                        ],
                        "climax": {"episode": 2, "quote": "第2集第3句台词"},
                        "ending": {"episode": 2, "quote": "第2集第2句台词"},
                    },
                    {
                        "name": "暴雨身世",
                        "reason": "身世线在第二三集反转",
                        "episode_numbers": [2, 3],
                        "beats": [
                            {"episode": 2, "quote": "第2集第1句台词"},
                            {"episode": 3, "quote": "第3集第1句台词"},
                        ],
                        "climax": {"episode": 3, "quote": "第3集第3句台词"},
                        "ending": {"episode": 3, "quote": "第3集第2句台词"},
                    },
                ]
            }

    patch_client_for(monkeypatch, angles, _LineLlm)
    result = harness.rpc(
        "narration.plan_variants",
        {
            "project_id": project_id,
            "modes": ["raw_clip"],
            "k": 2,
            "promo_tasks": ["pull_new"],
        },
    )
    status = _wait_terminal(harness, str(result["job_id"]))
    assert status["status"] == "completed", status.get("error")
    assert any("beats" in user and "quote" in user for _system, user in calls), (
        "零文案选题提示词必须要求带引文的故事线（beats/climax/ending）"
    )
    plans = plans_repo.list_by_batch(memory_db, project_id, str(result["job_id"]))
    assert [row["angle"] for row in plans] == ["药方调包", "暴雨身世"]
    for row in plans:
        plan = PlanData.model_validate(row["plan_data"])
        assert plan.promo_task == "pull_new", "默认形态：投流切片"
        assert plan.timeline, "按故事线选窗应产出非空时间轴"
        assert plan.storyline is not None
        assert plan.storyline.windows, "线内取场窗口回填到方案（卡面摘要数据源）"
        assert plan.storyline.climax is not None and plan.storyline.ending is not None
        roles = {window.role for window in plan.storyline.windows}
        assert {"climax", "ending"} <= roles


def test_raw_clip_story_lines_soft_and_hard_avoid_across_batches(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """跨批故事线去重：最近批生成过=软避（提示词劝换线），已导出成片=硬避（不再出）。"""
    from dramaclip.infra.storage.repos import exports as exports_repo

    project_id = _seed_raw_line_project(memory_db, tmp_path, sample_video, 3)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    harness.context.settings.update(_LLM_SETTINGS)
    calls: list[tuple[str, str]] = []

    class _EchoLlm:
        def __init__(self, *_a: Any, timeout_s: float = 60.0) -> None:
            self.timeout_s = timeout_s

        def chat_json(
            self, system: str, user: str, temperature: float = 0.3, **_k: Any
        ) -> dict[str, Any]:
            calls.append((system, user))
            return {
                "angles": [
                    {
                        "name": "药方调包",
                        "reason": "调包线",
                        "episode_numbers": [1, 2],
                        "beats": [
                            {"episode": 1, "quote": "第1集第1句台词"},
                            {"episode": 1, "quote": "第1集第2句台词"},
                        ],
                        "climax": {"episode": 2, "quote": "第2集第3句台词"},
                        "ending": {"episode": 2, "quote": "第2集第2句台词"},
                    },
                    {
                        "name": "暴雨身世",
                        "reason": "身世线",
                        "episode_numbers": [2, 3],
                        "beats": [
                            {"episode": 2, "quote": "第2集第1句台词"},
                            {"episode": 3, "quote": "第3集第1句台词"},
                        ],
                        "climax": {"episode": 3, "quote": "第3集第3句台词"},
                        "ending": {"episode": 3, "quote": "第3集第2句台词"},
                    },
                ]
            }

    patch_client_for(monkeypatch, angles, _EchoLlm)

    first = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 2},
    )
    assert _wait_terminal(harness, str(first["job_id"]))["status"] == "completed"
    first_plans = plans_repo.list_by_batch(memory_db, project_id, str(first["job_id"]))
    assert len(first_plans) == 2

    # 第二批：最近一批生成过 → 软避（提示词里劝换线），但同名同线仍可重出，不判死。
    calls.clear()
    second = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 2},
    )
    assert _wait_terminal(harness, str(second["job_id"]))["status"] == "completed"
    assert any("近期已生成过" in user and "药方调包" in user for _system, user in calls), (
        "软避：最近批已用故事线写进选题提示词"
    )

    # 导出其中一条（成片）→ 硬避：该角度进 excluded，不再允许被提出。
    exported_plan_id = str(first_plans[0]["id"])
    exports_repo.create(memory_db, project_id, exported_plan_id, "raw_clip")
    memory_db.execute(
        "UPDATE export_jobs SET status = 'completed' WHERE narration_plan_id = ?",
        (exported_plan_id,),
    )
    memory_db.commit()

    calls.clear()
    third = harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 2},
    )
    assert _wait_terminal(harness, str(third["job_id"]))["status"] == "completed"
    assert any("不得重复的角度" in user and "药方调包" in user for _system, user in calls), (
        "硬避：已导出成片的故事线进排除名单"
    )
    third_plans = plans_repo.list_by_batch(memory_db, project_id, str(third["job_id"]))
    assert third_plans, "硬避后仍由确定性故事线兜底出片"
    assert all(str(row["angle"]) != "药方调包" for row in third_plans), (
        "已导出的故事线不得再出"
    )


@pytest.mark.parametrize(
    ("exc", "fatal"),
    [
        (LlmQuotaExceeded("今日额度用尽"), True),
        (RuntimeError("HTTP 401 unauthorized"), True),
        (RuntimeError("403 forbidden"), True),
        (RuntimeError("磁盘空间不足"), True),
        (RuntimeError("disk full"), True),
        (RuntimeError("429 rate limited"), False),
        (ValueError("取材与第 1 条重叠 80%"), False),
        (RuntimeError("connection reset by peer"), False),
    ],
)
def test_plan_fatal_error_classification(exc: Exception, fatal: bool) -> None:
    assert is_fatal_job_error(exc) is fatal


def _patch_all_variants_fail(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[str],
    failure_factory,
) -> None:
    """把选题与成稿都桩掉：固定 k 条意图，成稿按序抛 failure_factory(i)。

    评分与变体间隔一并跳过——这组用例只验证批执行的失败策略，不烧 LLM、不 sleep。
    """

    def fake_angles(*args: Any, **kwargs: Any) -> list[flows_narration._Variant]:
        k = int(kwargs.get("k", args[5] if len(args) > 5 else 1))
        return [
            flows_narration._Variant(
                name=f"故障线 {i}", reason="", episode_numbers=[1], angle_block=""
            )
            for i in range(k)
        ]

    def fake_plan_one(*_args: Any, **_kwargs: Any) -> tuple[PlanData, list[str]]:
        index = len(calls) + 1
        calls.append(str(index))
        raise failure_factory(index)

    monkeypatch.setattr(plan_runner, "_traced_angle_variants", fake_angles)
    monkeypatch.setattr(plan_runner, "_plan_one", fake_plan_one)
    monkeypatch.setattr(plan_runner, "_score_batch", lambda *a, **k: None)
    monkeypatch.setattr(plan_runner, "_VARIANT_GAP_S", 0.0)


def test_consecutive_nonfatal_failures_do_not_abort_batch(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """T0-3：连续 3 条非致命失败不再 raise 停批，剩余变体仍被尝试，失败照常汇总。"""
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    calls: list[str] = []
    _patch_all_variants_fail(
        monkeypatch,
        calls,
        lambda i: RuntimeError(f"模拟瞬时故障 #{i}"),
    )

    job_id = str(harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 4},
    )["job_id"])
    status = _wait_terminal(harness, job_id)

    # 旧实现在第 3 条后 raise，_plan_one 只会被调 3 次且 job 走「异常终止」覆盖。
    assert calls == ["1", "2", "3", "4"], "非致命连续失败不应中断剩余变体"
    assert status["status"] == "failed"
    error = str(status.get("error") or "")
    assert "模拟瞬时故障 #4" in error, "逐条失败原因仍要汇总进 job 错误"
    assert "规划任务异常终止" not in error, "失败在单条守卫内消化，不应逃逸成外层异常"
    warnings = [
        str(m["params"]["message"])
        for m in harness.sent
        if m["method"] == "log.append" and m["params"]["level"] == "warning"
    ]
    assert any("继续尝试剩余方案" in line for line in warnings), (
        f"达到连续阈值应给一条继续警告：{warnings}"
    )
    assert job_id not in harness.context.cancel_events


def test_fatal_plan_error_stops_batch_immediately(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    sample_video: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """额度/鉴权/磁盘类致命错误第一条即停：不尝试后续变体，异常落到外层终态。"""
    project_id = _seed_project_with_analysis(memory_db, tmp_path, sample_video)
    harness = Harness(memory_db, tmp_path / "cache" / "analysis", data_dir=tmp_path)
    calls: list[str] = []
    _patch_all_variants_fail(
        monkeypatch,
        calls,
        lambda i: LlmQuotaExceeded(f"额度耗尽 #{i}"),
    )

    job_id = str(harness.rpc(
        "narration.plan_variants",
        {"project_id": project_id, "modes": ["raw_clip"], "k": 4},
    )["job_id"])
    status = _wait_terminal(harness, job_id)

    assert calls == ["1"], "致命错误必须立即停批，不继续烧后续调用"
    assert status["status"] == "failed"
    assert str(status.get("error") or "").startswith("规划任务异常终止: LlmQuotaExceeded")
    assert job_id not in harness.context.cancel_events
