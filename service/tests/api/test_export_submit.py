"""export.submit：把已规划好的方案排队渲染。

钉四件事：① 一条方案一个 export job；② 拒绝路径逐条给理由；
③ 可渲染性守卫——没配音的方案会被静默渲成哑片（§3.3.1 禁止级）；
④ 守卫不得假设"一条片属于一集"：跨集方案每一集的旁白段都要查到。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import export as export_api
from dramaclip.engines.narration.models import NarrationText, PlanData, TimelineSegment
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import plans as plans_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import Router, RpcRequest
from tests.conftest import register_job_executor


def _harness(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    context = SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        work_dir=tmp_path / "cache" / "analysis",
        settings={},
        notifier=Notifier(lambda _m: None),
        executor=register_job_executor(ThreadPoolExecutor(max_workers=2)),
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
    )
    router = Router()
    export_api.register(router, context)  # type: ignore[arg-type]
    return SimpleNamespace(context=context, router=router)


def _rpc(harness: SimpleNamespace, method: str, params: dict[str, Any]) -> Any:
    response = harness.router.dispatch(RpcRequest(id=method, method=method, params=params))
    if response.error is not None:
        raise AssertionError(f"{method} RPC 错误: [{response.error.code}] {response.error.message}")
    return response.result


def _dispatch(harness: SimpleNamespace, method: str, params: dict[str, Any]) -> Any:
    return harness.router.dispatch(RpcRequest(id=method, method=method, params=params))


class _ExplodingExecutor:
    def submit(self, *_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("pool unavailable")


def _voiced_plan(tmp_path: Path, mode: str = "full_narration") -> PlanData:
    """一条已配音的方案：音频文件真的落在盘上（守卫要 stat 它）。"""
    audio = tmp_path / "tts" / "full-1.mp3"
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"mp3")
    return PlanData(
        mode=mode,
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=1.25, audio="ducked", narration_id="full-1",
                subtitle_text="第一段解说",
            )
        ],
        narration_texts=[
            NarrationText(
                id="full-1",
                text="第一段解说，后面更狠——点进去看全集",
                audio_path=str(audio),
                duration=1.25,
            )
        ],
    )


def _seed_plan(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    plan_data: PlanData,
    *,
    status: str = "ready",
) -> tuple[str, str]:
    project_id = str(projects_repo.create(memory_db, "提交剧", str(tmp_path))["id"])
    plan_id = str(
        plans_repo.create(
            memory_db, project_id, plan_data.mode,
            sorted({segment.episode_id for segment in plan_data.timeline}),
            plan_data.model_dump(),
            status=status,
        )["id"]
    )
    return project_id, plan_id


def test_submit_creates_one_export_job_per_plan(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    project_id, plan_id = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert len(result["exports"]) == 1 and result["rejected"] == []
    entry = result["exports"][0]
    assert entry["plan_id"] == plan_id
    assert entry["export_id"] and entry["job_id"]

    jobs_row = harness.context.job_store.get(str(entry["job_id"]))
    assert jobs_row is not None and jobs_row["type"] == "export"
    assert len(exports_repo.list_by_project(memory_db, project_id)) == 1


def test_submit_failure_terminates_both_job_rows_and_clears_cancel_event(
    memory_db: sqlite3.Connection, tmp_path: Path
) -> None:
    """线程池拒绝导出投递时，jobs 与 export_jobs 不得都停在 pending。"""
    project_id, plan_id = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    harness = _harness(memory_db, tmp_path)
    harness.context.executor = _ExplodingExecutor()

    with pytest.raises(RuntimeError, match="pool unavailable"):
        export_api.submit(harness.context, {"plan_ids": [plan_id]})

    export_rows = exports_repo.list_by_project(memory_db, project_id)
    assert len(export_rows) == 1
    export_row = export_rows[0]
    assert export_row["status"] == exports_repo.STATUS_FAILED
    assert "投递失败" in str(export_row["error"])

    jobs = harness.context.job_store.list_recent(limit=10)
    assert len(jobs) == 1
    assert jobs[0]["status"] == "failed"
    assert "投递失败" in str(jobs[0]["error"])
    assert harness.context.cancel_events == {}


def test_submit_dedupes_plan_ids_within_one_call(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同一次调用里重复出现的 plan_id 只出一次片。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id, plan_id, plan_id]})
    assert len(result["exports"]) == 1, f"重复 plan_id 出了多部片：{result}"


def test_submit_rejects_each_bad_plan_with_its_own_reason(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """混合批次：坏的逐条给理由，好的一起走，不许一整批炸掉。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, good = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [good, "不存在的方案"]})
    assert [item["plan_id"] for item in result["exports"]] == [good]
    assert len(result["rejected"]) == 1
    assert result["rejected"][0]["plan_id"] == "不存在的方案"
    assert "不存在" in result["rejected"][0]["reason"]
    assert result["rejected"][0]["reason_code"] == "plan_not_found"


def test_submit_accepts_an_unvoiced_narration_plan(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """规划阶段故意不配音：有文案即可排队，导出作业里再合成。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    unvoiced = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=2.0, audio="ducked", narration_id="full-1"
            )
        ],
        narration_texts=[NarrationText(id="full-1", text="第一段解说，后面更狠——点进去看全集")],
    )
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, unvoiced)
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["rejected"] == []
    assert len(result["exports"]) == 1


def test_submit_accepts_a_plan_whose_audio_file_is_gone(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """音频丢了不挡提交：导出时按文案重合成。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    plan_data = _voiced_plan(tmp_path)
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, plan_data)
    Path(str(plan_data.narration_texts[0].audio_path)).unlink()
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["rejected"] == []
    assert len(result["exports"]) == 1


def test_submit_rejects_a_plan_that_is_not_ready(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(
        memory_db, tmp_path, _voiced_plan(tmp_path), status="generating"
    )
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["exports"] == []
    assert "generating" in result["rejected"][0]["reason"]
    assert result["rejected"][0]["reason_code"] == "plan_not_ready"


def test_submit_rejects_a_draft_plan(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """draft 过不了转化门禁，不能排队渲染。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(
        memory_db, tmp_path, _voiced_plan(tmp_path), status="draft"
    )
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["exports"] == []
    assert "方案状态为 draft，不可渲染" in result["rejected"][0]["reason"]
    assert result["rejected"][0]["reason_code"] == "plan_not_ready"


def test_submit_rejects_an_empty_timeline(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, PlanData(mode="raw_clip"))
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["exports"] == []
    assert "时间轴为空" in result["rejected"][0]["reason"]
    assert result["rejected"][0]["reason_code"] == "empty_timeline"


def test_submit_rejects_missing_copy_with_code(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """时间轴引用了不存在/空文案的解说段：归类 missing_copy，前端可回审查定位。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    broken = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=2.0, audio="ducked", narration_id="missing"
            )
        ],
    )
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, broken)
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["exports"] == []
    assert result["rejected"][0]["reason_code"] == "missing_copy"


def test_silent_modes_need_no_audio(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """raw_clip 没有旁白槽位，守卫对它是空转。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    silent = PlanData(
        mode="raw_clip",
        timeline=[TimelineSegment(episode_id="ep1", start=0.0, end=5.0, audio="original")],
    )
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, silent)
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["rejected"] == [], f"无解说模式被守卫误拦：{result}"
    assert len(result["exports"]) == 1


def _cross_episode_plan(tmp_path: Path, *, unvoiced: str = "") -> PlanData:
    """横跨两集的方案，两集各一个 ducked 槽位；unvoiced 点名的那集不给音频。

    两集的区间刻意完全重合（都是 0.0-1.25s）：守卫若按 (start, end) 认段
    而不按 (episode_id, start, end)，这两段就会被当成同一段素材。
    """
    timeline: list[TimelineSegment] = []
    texts: list[NarrationText] = []
    for index, episode_id in enumerate(("ep1", "ep2"), start=1):
        slot_id = f"full-{index}"
        audio_path: str | None = None
        if episode_id != unvoiced:
            audio = tmp_path / "tts" / f"{slot_id}-{episode_id}.mp3"
            audio.parent.mkdir(parents=True, exist_ok=True)
            audio.write_bytes(b"mp3")
            audio_path = str(audio)
        timeline.append(
            TimelineSegment(
                episode_id=episode_id, start=0.0, end=1.25, audio="ducked",
                narration_id=slot_id, subtitle_text=f"第{index}段解说",
            )
        )
        texts.append(
            NarrationText(
                id=slot_id,
                text=f"第{index}段解说，后面更狠——点进去看全集",
                audio_path=audio_path,
                duration=1.25,
            )
        )
    return PlanData(mode="full_narration", timeline=timeline, narration_texts=texts)


def test_submit_accepts_a_plan_spanning_two_episodes(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """守卫不得假设"一条片属于一集"。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    plan_data = _cross_episode_plan(tmp_path)
    assert len({segment.episode_id for segment in plan_data.timeline}) == 2, "夹具前提塌了"
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, plan_data)
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["rejected"] == [], f"跨集方案被守卫误拦：{result['rejected']}"
    assert len(result["exports"]) == 1


def test_submit_accepts_an_unvoiced_slot_in_the_second_episode(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """第二集尚未配音也可以提交：导出时补合成。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    plan_data = _cross_episode_plan(tmp_path, unvoiced="ep2")
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, plan_data)
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert result["rejected"] == []
    assert len(result["exports"]) == 1


@pytest.mark.parametrize("params", [{}, {"plan_ids": []}, {"plan_ids": "一个字符串"}])
def test_bad_plan_ids_are_rejected_at_the_rpc_boundary(
    memory_db: sqlite3.Connection, tmp_path: Path, params: dict[str, Any]
) -> None:
    harness = _harness(memory_db, tmp_path)
    response = _dispatch(harness, "export.submit", params)
    assert response.error is not None and response.error.code == -32406, response


def test_retry_rejects_empty_copy(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """守卫必须被 submit 与 retry 共用：没文案的旁白段不能渲。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    empty = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=2.0, audio="ducked", narration_id="full-1"
            )
        ],
        narration_texts=[NarrationText(id="full-1", text="")],
    )
    project_id, plan_id = _seed_plan(memory_db, tmp_path, empty)
    export_id = exports_repo.create(memory_db, project_id, plan_id, "full_narration")
    exports_repo.mark_failed(memory_db, export_id, "上一轮渲染失败")
    harness = _harness(memory_db, tmp_path)

    response = _dispatch(harness, "export.retry", {"export_id": export_id})
    assert response.error is not None and response.error.code == -32407, response
    assert exports_repo.get(memory_db, export_id)["status"] == exports_repo.STATUS_FAILED, (
        "拒绝必须发生在 CAS 复位之前"
    )


def test_cancelled_export_is_not_a_failure(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """点取消必须落 cancelled，不能演成出片失败。"""
    from dramaclip.infra.ffmpeg.runner import FfmpegError

    plan = _voiced_plan(tmp_path)
    project_id, plan_id = _seed_plan(memory_db, tmp_path, plan)
    export_id = exports_repo.create(memory_db, project_id, plan_id, "full_narration")
    harness = _harness(memory_db, tmp_path)
    job_id = harness.context.job_store.create("export", ref_id=export_id)

    def boom(*_a: object, **_k: object) -> None:
        row = exports_repo.get(memory_db, export_id)
        assert row is not None and row["status"] == "running"
        raise FfmpegError("已取消", cancelled=True)

    monkeypatch.setattr(export_api, "render_export", boom)
    monkeypatch.setattr(export_api, "_ensure_voiced", lambda _c, _r, data, **_k: data)

    export_api._run_export(
        harness.context,  # type: ignore[arg-type]
        job_id,
        export_api.ExportRun(
            export_id=export_id,
            project_id=project_id,
            plan_row=plans_repo.get(memory_db, plan_id) or {},
            plan_data=plan,
            cancel_event=threading.Event(),
        ),
    )
    assert harness.context.job_store.get(job_id)["status"] == "cancelled"
    row = exports_repo.get(memory_db, export_id)
    assert row is not None and row["status"] == exports_repo.STATUS_CANCELLED


def test_pre_cancelled_export_never_renders(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    plan = _voiced_plan(tmp_path)
    project_id, plan_id = _seed_plan(memory_db, tmp_path, plan)
    export_id = exports_repo.create(memory_db, project_id, plan_id, "full_narration")
    harness = _harness(memory_db, tmp_path)
    job_id = harness.context.job_store.create("export", ref_id=export_id)
    called: list[int] = []
    monkeypatch.setattr(export_api, "render_export", lambda *_a, **_k: called.append(1))
    cancel = threading.Event()
    cancel.set()
    export_api._run_export(
        harness.context,  # type: ignore[arg-type]
        job_id,
        export_api.ExportRun(
            export_id=export_id,
            project_id=project_id,
            plan_row=plans_repo.get(memory_db, plan_id) or {},
            plan_data=plan,
            cancel_event=cancel,
        ),
    )
    assert called == []
    assert harness.context.job_store.get(job_id)["status"] == "cancelled"
    row = exports_repo.get(memory_db, export_id)
    assert row is not None and row["status"] == exports_repo.STATUS_CANCELLED


def test_ensure_voiced_fails_when_synthesis_leaves_a_slot_silent(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """合成失败留下无音槽位：必须失败，绝不静默改播原声出片。"""
    plan = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=2.0, audio="narration", narration_id="a"
            )
        ],
        narration_texts=[NarrationText(id="a", text="后面更狠——点进去看全集")],
    )
    project_id, plan_id = _seed_plan(memory_db, tmp_path, plan)
    harness = _harness(memory_db, tmp_path)
    plan_row = plans_repo.get(memory_db, plan_id)
    assert plan_row is not None
    from dramaclip.api import narration as narration_api

    monkeypatch.setattr(narration_api, "_voice", lambda _c, data, _s, _d, **_k: data)
    with pytest.raises(ValueError, match="旁白音频合成失败"):
        export_api._ensure_voiced(harness.context, plan_row, plan)  # type: ignore[arg-type]


def test_submit_rejects_aigc_without_producer_code(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开启隐式标识但编码为空：submit 即拒（早于渲染），不跑半小时才报错。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    harness = _harness(memory_db, tmp_path)
    harness.context.settings = {"export.aigc_metadata": "true"}
    response = _dispatch(harness, "export.submit", {"plan_ids": [plan_id]})
    assert response.error is not None
    assert "提供者编码" in response.error.message


def test_submit_accepts_aigc_with_producer_code(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    harness = _harness(memory_db, tmp_path)
    harness.context.settings = {
        "export.aigc_metadata": "true",
        "export.aigc_producer_code": "001191330106MA2C91330100Y43",
    }
    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert len(result["exports"]) == 1


def test_retry_with_empty_aigc_producer_hard_fails_before_render(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """retry 绕过 submit 守卫：渲染遍必须自守（审查 Important#1）。

    开启隐式标识但编码空时重试一条失败导出——retry 不经 submit，若渲染遍不守卫，
    就会把 ContentProducer="" 的法定无效标静默交付。钉住：encoder.export_plan 绝不
    被触达，导出落 failed 且账面带 AIGC 提供者编码提示（同一守卫也兜 submit→渲染
    之间清空编码的排队竞态）。
    """
    plan = _voiced_plan(tmp_path)
    project_id, plan_id = _seed_plan(memory_db, tmp_path, plan)
    export_id = exports_repo.create(memory_db, project_id, plan_id, "full_narration")
    exports_repo.mark_failed(memory_db, export_id, "上一轮渲染失败")
    harness = _harness(memory_db, tmp_path)
    harness.context.settings = {"export.aigc_metadata": "true"}  # 编码空

    reached: list[int] = []

    def must_not_render(*_a: object, **_k: object) -> None:
        reached.append(1)
        raise AssertionError("encoder.export_plan 不该被触达：AIGC 守卫应先硬失败")

    monkeypatch.setattr(export_api.encoder, "export_plan", must_not_render)
    # 渲染前置（硬编探测/标题生成）打桩保密闭——本用例测的是 AIGC 守卫，不是这些增强项。
    monkeypatch.setattr(export_api.encoder, "pick_hw_encoder", lambda: None)
    monkeypatch.setattr(export_api, "_ensure_titles", lambda *_a, **_k: None)

    result = _rpc(harness, "export.retry", {"export_id": export_id})
    harness.context.executor.shutdown(wait=True)  # 等执行池把这条 retry 跑成终态

    assert reached == [], "渲染缝被触达：空编码守卫没拦住 retry"
    row = exports_repo.get(memory_db, export_id)
    assert row is not None and row["status"] == exports_repo.STATUS_FAILED
    assert "提供者编码" in str(row["error"]), f"失败理由不是 AIGC 守卫：{row['error']}"
    job = harness.context.job_store.get(str(result["job_id"]))
    assert job is not None and job["status"] == "failed"


# ------------------------------------------------------------- 导出守卫分级（软提醒不拦）


def test_submit_accepts_plan_with_only_soft_advisory(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """收尾违禁 CTA 已降级为 advisory：导出守卫不再以 plan_defect 拒绝。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    soft = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=0.0, end=2.0, audio="ducked", narration_id="a"
            )
        ],
        narration_texts=[NarrationText(id="a", text="关注我看全集")],
    )
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, soft)
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})

    assert result["rejected"] == [], f"软提醒不该挡导出：{result['rejected']}"
    assert len(result["exports"]) == 1


def test_submit_still_rejects_hard_timeline_blocker(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """负起点等时间轴硬伤仍以 plan_defect 拒绝（软/硬分级不能放跑坏时间轴）。"""
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    hard = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(
                episode_id="ep1", start=-1.0, end=2.0, audio="ducked", narration_id="a"
            )
        ],
        narration_texts=[NarrationText(id="a", text="后面更狠——点进去看全集")],
    )
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, hard)
    harness = _harness(memory_db, tmp_path)

    result = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})

    assert result["exports"] == []
    rejection = result["rejected"][0]
    assert rejection["reason_code"] == "plan_defect"
    assert "起点为负" in rejection["reason"]


def _quality_row(code: str) -> dict[str, Any]:
    return {
        "target": "quality",
        "rule_id": code,
        "reason_code": code,
        "layer": "quality",
        "dimension": "Q1",
        "quality_level": "L1",
        "severity": "hard",
        "message": code,
        "fix_hint": "重写",
        "evidence": [],
    }


def test_submit_quality_hold_rejected_then_force_releases(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    plans_repo.set_gate(
        memory_db,
        plan_id,
        status="needs_review",
        defects_json=json.dumps([_quality_row("quality_hook_failed")], ensure_ascii=False),
    )
    harness = _harness(memory_db, tmp_path)

    blocked = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert blocked["exports"] == []
    assert blocked["rejected"][0]["reason_code"] == "quality_hold"
    assert "强制导出" in blocked["rejected"][0]["reason"]

    forced = _rpc(
        harness,
        "export.submit",
        {"plan_ids": [plan_id], "force_quality_hold": True, "override_reason": "人工确认"},
    )
    assert len(forced["exports"]) == 1 and forced["rejected"] == []


def test_submit_draft_cannot_be_forced(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(
        memory_db, tmp_path, _voiced_plan(tmp_path), status="draft"
    )
    harness = _harness(memory_db, tmp_path)

    result = _rpc(
        harness,
        "export.submit",
        {"plan_ids": [plan_id], "force_quality_hold": True},
    )
    assert result["exports"] == []
    assert result["rejected"][0]["reason_code"] == "plan_not_ready"


def test_submit_untested_allowed_by_project_switch(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(export_api, "_run_export", lambda *_a, **_k: None)
    _project_id, plan_id = _seed_plan(memory_db, tmp_path, _voiced_plan(tmp_path))
    plans_repo.set_gate(
        memory_db,
        plan_id,
        status="needs_review",
        defects_json=json.dumps([_quality_row("quality_hook_untested")], ensure_ascii=False),
    )
    harness = _harness(memory_db, tmp_path)
    assert _rpc(harness, "export.submit", {"plan_ids": [plan_id]})["exports"] == []

    harness.context.settings["export.allow_untested_quality"] = "1"
    allowed = _rpc(harness, "export.submit", {"plan_ids": [plan_id]})
    assert len(allowed["exports"]) == 1 and allowed["rejected"] == []
