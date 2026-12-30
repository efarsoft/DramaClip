"""RPC 执行池分工：轻量查询走专用小池，长任务不再饿死任务列表（2026-10-28 实测立案）。

2026-11-26 修正：分类只认显式清单。历史上按 jobs./system./models. 前缀兜底，把写方法
（jobs.clear_finished、models.download、export.import_settlement_csv）送进只读连接——
结算 CSV 回填匹配到作品即必失败；任务清理靠 JobStore 自带写连接侥幸成功，但写操作占了
查询通道，读写分离名存实亡。本文件同时钉死：写方法永不进轻量清单，清单不得有僵尸项。
"""

import pathlib
import re

import pytest

from dramaclip.service_app import EXPLICIT_LIGHT_QUERIES, _is_light_query

# 写库/写文件/长耗时方法：只允许走工作池（可写连接 + 足够线程）。
WRITE_OR_HEAVY = frozenset(
    {
        "system.shutdown",
        # 聚合入口：单次调用内串行跑 health（含 force 探测）+ 两个安装态，
        # 留给工作池，不占两线程的只读小池（A0-4）。
        "system.recheck",
        # 聚合入口：GPU 快照 + device_profile（dev 态探针要 import torch 并真算一次，
        # 真机冷启 4.5s）+ ffmpeg 版本子进程。留在只读小池会把 3 个工人占住，
        # project.list 跟着排队（2026-12-05 实锤启动期 0.8s 排队警告）。
        "system.health",
        "project.create",
        "project.delete",
        "project.rename",
        "project.update_settings",
        "project.duplicate",
        "project.scan_episodes",
        "project.ensure_covers",
        "project.reorder_episodes",
        # 首屏概览：逐集读分析行并算档案哈希，几十集是工作池的量级；梗概还要真调 LLM。
        # 两条同族一起留在工作池，别让只读小池的 3 个工人被首屏占住。
        "project.overview",
        "project.overview_narrative",
        # 故事线候选生成：可能重建剧集档案并跑云端选题 LLM，与梗概同留工作池。
        "project.overview_storylines",
        "analysis.update_asr",
        "analysis.speaker_mapping",
        "analysis.rebuild_speakers",
        # 剧集档案读的是全项目每集转写的 JSON 并逐集算哈希（43 集量级），不是小查询；
        # 重算还要写 story_bibles。两者都留在工作池，别让它们挤掉只读小池的 3 个工人。
        "analysis.story_bible",
        "analysis.rebuild_story_bible",
        # 故事理解：读全项目分析并现算哈希、重算写 story_understandings、
        # 导出落盘 MD/JSON，三条同族都留在工作池。
        "analysis.story_understanding",
        "analysis.rebuild_story_understanding",
        "analysis.export_story_understanding",
        "analysis.resync_semantic",
        # 角色名归一（0.2.8 F 线）：三条都要遍历全剧每集 asr_segments 数字数，
        # alias_table 带 aliases / rename_apply 还要写 project settings（一次原子双键）。
        "analysis.speaker_alias_table",
        "analysis.speaker_rename_preview",
        "analysis.speaker_rename_apply",
        # 跨集角色命名：扫描/解析/采纳/忽略会写建议表与人物映射，AI 解析还要跑云端
        # LLM，与 rename 同族留在工作池，不进只读小池。
        "analysis.character_suggestions",
        "analysis.character_resolve",
        "analysis.character_resolve_ai",
        "analysis.character_adopt",
        "analysis.character_dismiss",
        # 音色库（0.2.8 A 线）：create 要复制 seed 并递归算 sha256、跑参考音质检；
        # import 还要多走一遍查重与说话人数探测（ASR 一次几秒），比 create 更重；
        # archive 会写行 + 发一条「还有 N 个项目绑着」的通知。
        "voice.list",
        "voice.create",
        "voice.import",
        "voice.update",
        "voice.archive",
        "voice.extract_from_project",
        "voice.project_state",
        "project.set_voice",
        "analysis.start",
        "analysis.cancel",
        "analysis.episodes",
        "analysis.episode_detail",
        # 全剧 ASR + 画面轨一次性拼装，是服务端最重的读；桌面端已无调用，
        # 仅 agent 生产链在用。放工作池，不再占只读小池的 1/3（2026-12-09）。
        "analysis.results",
        "analysis.export_transcripts",
        "narration.plan_variants",
        "narration.recommend_modes",
        # 草稿音合成：写盘 + 拉 TTS 引擎（3.11 worker 冷启数十秒），不是纯读。
        "narration.draft_audio",
        "narration.generate_titles",
        "narration.update_titles",
        "narration.set_cta",
        "export.submit",
        "export.quick_cut",
        "export.auto_batch",
        "export.retry",
        "export.ensure_covers",
        "export.platform_covers",
        "export.delete",
        "export.selfcheck",
        "export.set_publish_data",
        "export.import_settlement_csv",
        # 历史表现回流要扫描发布/导出记录并按模式、弧光聚合，留在工作池。
        "export.performance_hint",
        # 探测型：起子进程 import torch/funasr（冷启动 20~115s，2026-12-05 实测）。
        # 留在只读小池会把 3 个工人全占死，project.list 跟着排队吃 -32090。
        "models.list",
        "models.llama_install",
        # 语音运行时安装：归档下载与解压落位（作业体在线程里跑，入口仍算写操作）。
        "models.audiocpp_install",
        # 离线包导入：逐个归档算 SHA256 + 解压，工作池。
        "models.runtime_import_local",
        "models.download",
        "models.clean_residue",
        "models.clean_orphan",
        "models.import_commit",
        "models.import_forget",
        "models.delete",
        "bgm.generate",
        "bgm.import",
        "bgm.rescan",
        "jobs.cancel",
        "jobs.clear_finished",
        # 自动链建立与人工介入：写 production_chains 并做版本 CAS，走工作池。
        "production_chain.start",
        "production_chain.pause",
        "production_chain.resume",
        "production_chain.cancel",
        "engines.selftest",
        "engines.selftest_results",
        "engine_configs.create",
        "engine_configs.update",
        "engine_configs.delete",
        "engine_configs.enable",
        "engine_configs.test",
        "settings.update",
        "tts.preview",
        "tts.clean_reference",
        "tts.auto_voice",
        "prompts.save",
        "prompts.reset",
        # 模式卡覆盖（0.2.9 A 批）：写 settings + 回填运行时快照，与 prompts.save 同族。
        "modes.meta.update",
        "modes.meta.reset",
        # 变体的建/改/归档（0.2.9 C 批）：同一族写法。
        "modes.template.create",
        "modes.template.update",
        "modes.template.archive",
        "modes.template.apply",
        "modes.template.reset_global",
        "modes.template.duplicate",
        "modes.template.export",
        "modes.template.import",
        "modes.template.from_plan",
        "modes.template.validate",
        "engine_configs.models",
        "tools.extract_start",
        "tools.get_result",
        "tools.asr_start",
        "tools.rewrite",
        "tools.tts",
        "tools.usage",
        "tools.cleanup",
    }
)


def _protocol_names() -> set[str]:
    protocol = pathlib.Path(__file__).resolve().parents[2] / "protocol" / "ts" / "index.ts"
    if not protocol.is_file():
        pytest.skip("协议文件不在（非仓库运行）")
    text = protocol.read_text(encoding="utf-8")
    block = text.split("export const METHOD_NAMES = [", 1)[1].split("] as const;", 1)[0]
    # 方法名允许多段（modes.meta.list 起有三段命名空间.子域.方法），逐段收全
    return set(re.findall(r"'([a-z_]+(?:\.[a-z_0-9]+)+)'", block))


def test_job_and_status_queries_are_light() -> None:
    assert _is_light_query("models.audiocpp_status")
    assert _is_light_query("models.llama_status")
    assert _is_light_query("jobs.list")
    assert _is_light_query("jobs.get")
    assert _is_light_query("analysis.status")
    assert _is_light_query("export.get")
    assert _is_light_query("system.ping")


def test_write_methods_never_route_to_read_lane() -> None:
    """只读连接上执行写语句必抛 readonly 错误（2026-11-26 临时库复现）。

    这些方法一旦被判成轻量查询，轻则结算回填失败，重则写操作占满查询通道。
    """
    for method in (
        "jobs.cancel",
        "jobs.clear_finished",
        "models.download",
        "models.audiocpp_install",
        "models.import_commit",
        "export.import_settlement_csv",
        "export.set_publish_data",
        "settings.update",
        "narration.plan_variants",
    ):
        assert not _is_light_query(method), f"{method} 是写/长任务，不能走只读小池"


def test_probe_queries_stay_out_of_read_lane() -> None:
    """探测型查询（子进程/扫盘）不进只读小池：2026-12-05 项目列表被它饿死。"""
    assert not _is_light_query("models.list")
    assert not _is_light_query("models.audiocpp_install")


def test_long_running_calls_stay_in_work_pool() -> None:
    assert not _is_light_query("narration.plan_variants")
    assert not _is_light_query("export.submit")
    assert not _is_light_query("bgm.generate")
    assert not _is_light_query("tools.tts")


def test_every_protocol_rpc_is_classified() -> None:
    """协议全覆盖：每个 RPC 必须落进「纯读小池」或「工作池」之一，二选一缺号即红。"""
    names = _protocol_names()
    light = {name for name in names if _is_light_query(name)}
    assert light == set(EXPLICIT_LIGHT_QUERIES), "轻量清单与协议集合不一致（有僵尸项或漏登记）"
    assert names - light == WRITE_OR_HEAVY, (
        "未分类 RPC：判定它是长任务/写操作就补进 WRITE_OR_HEAVY，"
        "是纯读查询就补进 EXPLICIT_LIGHT_QUERIES——新 RPC 必须做一次副作用评估"
    )
    assert not (light & WRITE_OR_HEAVY)


def test_rpc_lane_is_not_starved_by_a_full_job_pool() -> None:
    """作业池占满时 RPC 仍要能立刻执行（2026-12-04 立 case）。

    事故形状：作业体与 RPC 分发共用一个池。出片时 6 条导出各占一条线程跑一两小时，
    池满 → 每条 RPC 都在作业后面排队 → `project.create` 这种毫秒级调用也超时，
    用户看到的是「出片时创建不了项目」「到处 RPC 远程错误」。
    """
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    from dramaclip.service_app import ServiceApp
    from dramaclip.transport.rpc import Router, RpcRequest

    app = ServiceApp("127.0.0.1:0", "t")
    delivered: list[dict] = []
    app._connection = SimpleNamespace(send=lambda payload: delivered.append(payload))
    router = Router()
    # 非轻量方法 → 必须走 RPC 工作池（轻量清单之外的都归这条道）
    router.register("project.create", lambda _params: {"ok": True})

    job_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="job")
    rpc_executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc")
    query_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc-query")
    gate = threading.Event()
    job_executor.submit(gate.wait)  # 唯一的作业线程被一条「长任务」占死
    try:
        request = RpcRequest(id="c1", method="project.create", params={})
        app._on_message(
            request.model_dump(exclude_none=True), router, router, rpc_executor, query_executor
        )
        # 旧实现下这条 RPC 会排在 gate.wait 后面，直到测试超时才拿到线程
        for _ in range(100):
            if delivered:
                break
            threading.Event().wait(0.05)
        assert delivered, "作业池占满时 RPC 被饿死：分发没有走独立池"
        assert delivered[0]["id"] == "c1"
    finally:
        gate.set()
        app._connection = None
        job_executor.shutdown(wait=True)
        rpc_executor.shutdown(wait=True)
        query_executor.shutdown(wait=True)


def test_real_router_write_methods_use_the_write_connection(
    tmp_path: pathlib.Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R0-1：真实 ``_on_message → executor → Router`` 写链集成证据。

    三个写方法分别改任务表、模型任务表和结算记录。读路由使用同一套 API，但绑定
    ``mode=ro`` 连接；一旦任何写方法误入只读通道，SQLite 会直接拒绝并回内部错误。
    因此三条都成功本身就是「没有请求落入只读连接」的可执行证据。
    """
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor
    from types import SimpleNamespace

    from dramaclip.api import export as export_api
    from dramaclip.api import jobs as jobs_api
    from dramaclip.api import models as models_api
    from dramaclip.engines.narration.models import PlanData, TimelineSegment
    from dramaclip.infra import jobs as jobs_mod
    from dramaclip.infra.model_manager import downloader
    from dramaclip.infra.storage import db
    from dramaclip.infra.storage.repos import episodes as episodes_repo
    from dramaclip.infra.storage.repos import exports as exports_repo
    from dramaclip.infra.storage.repos import plans as plans_repo
    from dramaclip.infra.storage.repos import projects as projects_repo
    from dramaclip.service_app import ServiceApp
    from dramaclip.transport.notify import Notifier
    from dramaclip.transport.rpc import Router

    db_file = tmp_path / "router-write.db"
    write_conn = db.connect(db_file)
    db.migrate(write_conn)
    read_conn = db.connect_readonly(db_file)

    def _context(conn) -> SimpleNamespace:
        return SimpleNamespace(
            conn=conn,
            data_dir=tmp_path,
            work_dir=tmp_path / "work",
            settings={},
            job_store=jobs_mod.JobStore(conn),
            cancel_events={},
            notifier=Notifier(lambda _message: None),
        )

    def _router(context: SimpleNamespace) -> Router:
        router = Router()
        jobs_api.register(router, context)  # type: ignore[arg-type]
        models_api.register(router, context)  # type: ignore[arg-type]
        export_api.register(router, context)  # type: ignore[arg-type]
        return router

    write_context = _context(write_conn)
    read_context = _context(read_conn)
    write_router = _router(write_context)
    read_router = _router(read_context)

    # jobs.clear_finished：先造一条终态任务。
    finished_id = write_context.job_store.create("export", ref_id="old-export")
    write_context.job_store.mark_completed(finished_id)

    # export.import_settlement_csv：造一条可回填的成片与发布记录。
    source = tmp_path / "ep1.mp4"
    source.write_bytes(b"x")
    project_id = str(projects_repo.create(write_conn, "集成测试剧", str(tmp_path))["id"])
    episodes_repo.replace_all(
        write_conn,
        project_id,
        [{"episode_number": 1, "source_path": str(source), "duration": 120.0}],
    )
    episode_id = str(episodes_repo.list_by_project(write_conn, project_id)[0]["id"])
    plan_data = PlanData(
        mode="full_narration",
        timeline=[
            TimelineSegment(episode_id=episode_id, start=0.0, end=10.0, audio="narration")
        ],
    )
    plans_repo.create(
        write_conn,
        project_id,
        "full_narration",
        [episode_id],
        plan_data.model_dump(),
        status="ready",
    )
    plan_id = str(plans_repo.list_by_project(write_conn, project_id)[0]["id"])
    export_id = str(exports_repo.create(write_conn, project_id, plan_id, "full_narration"))
    exports_repo.set_publish_data(
        write_conn,
        export_id,
        {"platform": "抖音", "plays": 100, "retention_pct": 50, "video_id": "vid-1"},
    )

    # 下载器与真加载自检不在本用例验收面：只要求它完成一次可收尾的下载。
    monkeypatch.setattr(models_api, "_verify_landing", lambda *_args: (True, ""))
    monkeypatch.setattr(models_api, "_auto_selftest", lambda *_args: None)
    # 本用例只验路由/连接，不验资产识别；避免 detect_status 首次导入 FunASR。
    monkeypatch.setattr(models_api.registry, "find", lambda *_args: None)

    def _fake_download(
        _spec: object,
        _models_dir: pathlib.Path,
        _notifier: object,
        _cancel: threading.Event,
        on_done: threading.Event,
        **kwargs: object,
    ) -> None:
        on_result = kwargs.get("on_result")
        assert callable(on_result)
        on_result("done", "")
        on_done.set()

    monkeypatch.setattr(downloader, "download_in_background", _fake_download)

    app = ServiceApp("127.0.0.1:0", "test-token")
    delivered: list[dict] = []
    app._connection = SimpleNamespace(send=delivered.append)
    requests = [
        {"jsonrpc": "2.0", "id": "clear", "method": "jobs.clear_finished", "params": {}},
        {
            "jsonrpc": "2.0",
            "id": "download",
            "method": "models.download",
            "params": {"model_id": "audiocpp-moss-asr"},
        },
        {
            "jsonrpc": "2.0",
            "id": "csv",
            "method": "export.import_settlement_csv",
            "params": {"csv_text": "作品ID,结算金额,发布账号\nvid-1,128.5,主号\n"},
        },
    ]

    with (
        ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc") as rpc_executor,
        ThreadPoolExecutor(max_workers=1, thread_name_prefix="rpc-query") as query_executor,
    ):
        try:
            for payload in requests:
                app._on_message(
                    payload, write_router, read_router, rpc_executor, query_executor
                )

            deadline = time.monotonic() + 10.0
            while len(delivered) < len(requests) and time.monotonic() < deadline:
                time.sleep(0.01)
            assert len(delivered) == len(requests), delivered

            responses = {str(item["id"]): item for item in delivered}
            assert all("error" not in responses[key] for key in ("clear", "download", "csv"))
            assert responses["clear"]["result"] == {"deleted": 1}
            assert responses["csv"]["result"]["matched"] == 1

            download_job_id = str(responses["download"]["result"]["job_id"])
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                job = write_context.job_store.get(download_job_id)
                if job is not None and job["status"] == "completed":
                    break
                time.sleep(0.01)
            else:
                pytest.fail("models.download 看门狗没有在写连接上收成 completed")

            publish = exports_repo.get(write_conn, export_id)["publish_data"]
            assert publish["settlement_amount"] == 128.5
            assert publish["publish_account"] == "主号"
        finally:
            app._connection = None
            read_conn.close()
            write_conn.close()


def test_readonly_connection_physically_rejects_writes(tmp_path: pathlib.Path) -> None:
    """P0-1 物理根基：写方法走写连接、读方法走只读连接，整个策略成立的底层假设
    是 connect_readonly 的连接**确实拒绝写**——11-25 §5.2 临时库复现过但没固化。

    一旦 URI mode=ro 在某驱动/OS 组合下静默失效（能写），上面「写方法绝不进只读
    清单」的分类正确性就失去意义：写操作会真的落到「本该只读」的那条连接上。
    这条把物理前提钉死在测试里，读写分离不是纸面约定。
    """
    import sqlite3

    from dramaclip.infra.storage import db

    db_file = tmp_path / "ro.db"
    write_conn = db.connect(db_file)
    db.migrate(write_conn)
    write_conn.close()

    ro = db.connect_readonly(db_file)
    try:
        # 读照常（WAL 只读不碰写锁）
        assert ro.execute("SELECT count(*) FROM schema_migrations").fetchone() is not None
        with pytest.raises(sqlite3.OperationalError, match="[Rr]eadonly"):
            ro.execute("INSERT INTO schema_migrations(name) VALUES ('zz')")
    finally:
        ro.close()
