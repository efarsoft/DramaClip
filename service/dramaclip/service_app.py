"""服务装配：存储初始化、路由、执行池与连接生命周期（docs/service/00 启动时序）。"""

from __future__ import annotations

import faulthandler
import logging
import os
import shutil
import signal
import sqlite3
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dramaclip import PROTOCOL_VERSION, __version__
from dramaclip.api import build_router
from dramaclip.api import models as models_api
from dramaclip.api import tools as tools_api
from dramaclip.api.agent_gateway import AgentGateway
from dramaclip.context import AppContext, llm_trace_dir
from dramaclip.engines import llm_trace
from dramaclip.engines.analysis.runtime import AnalysisRuntime
from dramaclip.flows import resume as resume_flow
from dramaclip.infra import (
    config,
    gpu,
    jobs,
    llama_device,
    metrics,
    paths,
    process_guard,
    secrets,
)
from dramaclip.infra import logging as logging_setup
from dramaclip.infra.model_manager import registry
from dramaclip.infra.single_flight import SingleFlight
from dramaclip.infra.storage import backup, db
from dramaclip.infra.storage.repos import episodes as episodes_repo
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.infra.storage.repos import projects as projects_repo
from dramaclip.transport.connection import HandshakeError, ServiceConnection
from dramaclip.transport.dispatcher import (
    RpcDispatchBusy,
    RpcDispatcher,
    busy_response,
    execute_request,
)
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import (
    INTERNAL_ERROR,
    PARSE_ERROR,
    Router,
    RpcRequest,
    RpcResponse,
    error_response,
)

_STOP_POLL_SECONDS = 1.0

RPC_WORKERS = 6
# 执行池配额（2026-12-05 A0-5 背压）：worker + 允许排队深度。
# ThreadPoolExecutor 默认队列无界：池满时请求静默排队，靠客户端预算超时「自杀」，
# 用户看到的是「到处 RPC 错误」。显式配额把「排队到超时」换成「立刻回 busy」，
# busy 是明确的「未执行、可重试」，比无声等待诚实。
RPC_CAPACITY = RPC_WORKERS + 6
# 只读小池：2 个工人对「首屏五路 + 5s 轮询」太窄（2026-11-12 实测排队超时）。
# 单飞（A0-2）与聚合（A0-4）已经把并发面降下来，这里只补 1 个工人消化稳态，
# 不靠堆线程治排队；超出配额仍走 busy。
QUERY_WORKERS = 3
QUERY_CAPACITY = QUERY_WORKERS + 4
"""RPC 执行池线程数（与作业池分开，2026-12-04 立案）。

事故形状：作业（analysis/export/narration/selfcheck 的作业体）与 RPC 分发原先
共用一个池（`max_parallel_jobs + 2`）。出片时 6 条导出各占一条线程跑一两个小时，
池满后**每一条 RPC 都在作业后面排队**——`project.create` 这种毫秒级调用也会在
客户端 30s 超时，用户看到的就是「出片时创建不了项目」「到处 RPC 远程错误」。
池分开后：作业再满也不影响 RPC；RPC 自己重也只拖慢自己那一池。
"""



# 纯读查询显式清单：决定请求走**只读连接**，错收一个写方法就是生产上的
# `attempt to write a readonly database`。**禁止再按前缀/后缀兜底**——前缀不是
# 副作用分类（2026-11-26 复核）：jobs.cancel / jobs.clear_finished / models.download /
# export.import_settlement_csv 都曾被判成轻量查询。其中结算 CSV 走 context.conn 落库，
# 匹配到作品即必失败；任务清理因 JobStore 自带写连接侥幸成功，但写操作跑在查询通道上，
# 读写分离名存实亡。新增 RPC 默认走工作池（可写）；要进小池必须在下表显式登记，
# tests/test_service_app_pool.py 以协议全覆盖钉死分类不缺号、且写方法不得入表。
EXPLICIT_LIGHT_QUERIES = frozenset(
    {
        # analysis.results 不在此表（2026-12-09）：桌面端已无调用（「完整文案」弹窗
        # 改按集拉 episode_detail），仅余 agent 生产链；它是全剧 ASR + 画面轨的
        # 最重读，占 3 工人小池的 1/3 会把 project.list 等首屏读挤成排队。进工作池。
        "analysis.status",
        "bgm.library",
        "bgm.runtime_status",
        "engine_configs.list",
        "export.ab_report",
        "export.get",
        "export.list",
        "export.list_works",
        "export.publish_report",
        "jobs.get",
        "jobs.list",
        "models.import_inspect",
        "models.import_records",
        "models.audiocpp_status",
        "models.llama_status",
        "models.orphan_list",
        "models.verify",
        "narration.get_plan",
        "narration.list_plans",
        # 待审查方案计数：纯聚合读（count over plans 与 export_jobs），无副作用。
        "narration.pending_review",
        "narration.list_styles",
        "narration.llm_traces",
        "narration.plan_trace",
        "narration.publish_pack",
        "project.dashboard_summary",
        "project.get",
        "project.list",
        # 自动链状态查询：按主键或项目索引的小读，走只读小池；写动作在工作池。
        "production_chain.get",
        "production_chain.list",
        "modes.meta.list",
        "prompts.list",
        "settings.get",
        "subtitle.list_presets",
        "subtitle.safe_zone",
        "system.ping",
    }
)


def _open_db(data_dir: Path) -> sqlite3.Connection:
    """主连接：绑密钥并把存量明文密钥转密——备份前完成，备份里只落密文。"""
    conn = db.connect(paths.db_path(data_dir))
    secrets.attach(conn, data_dir, migrate=True)
    return conn


def _open_read_db(data_dir: Path) -> sqlite3.Connection:
    """只读连接：同一把密钥，只解不建；prompts 等读设置时不会撞上密文。"""
    conn = db.connect_readonly(paths.db_path(data_dir))
    secrets.attach(conn, data_dir, create=False)
    return conn


def _open_read_context(
    context: AppContext, data_dir: Path
) -> tuple[AppContext, sqlite3.Connection]:
    """读写分离的只读上下文与连接，避免 run() 内联装配稀释启动主流程。"""
    import dataclasses

    conn = _open_read_db(data_dir)
    return dataclasses.replace(context, conn=conn), conn


def _bootstrap_voices(context: AppContext) -> None:
    """音色库启动账：旧设置回填 + 内置卡上架（0.2.8 A-M1/A-M4）。

    单独成函数而不是在 `run()` 里内联两行：这是**唯一**的启动副作用，将来加
    「内置卡补卡」「旧卡迁移」都从这里进，主流程不因为音色线越改越长。
    """
    from dramaclip.flows import voice_presets

    counts = voice_presets.bootstrap(context)
    if counts["builtin"] or counts["migrated"]:
        logging.getLogger(__name__).info(
            "[voice] 启动账：内置卡 %s 张、旧设置回填 %s 张", counts["builtin"], counts["migrated"]
        )


#: 看门狗栈每分钟一份全线程转储，真机满线程时单文件可涨到数十 MB；按大小滚动。
_WATCHDOG_MAX_BYTES = 8 * 1024 * 1024
_WATCHDOG_BACKUP_COUNT = 2


def _rotate_watchdog_if_oversized(path: Path) -> None:
    """超阈值时把 watchdog.log 滚动为 .1/.2，只保留最近 ``_WATCHDOG_BACKUP_COUNT`` 份。

    只在看门狗单线程内、追加前调用，无需加锁；滚动本身失败（占用/权限）不能阻断
    后续栈转储，故吞掉 OSError——大不了继续往原文件追加。
    """
    try:
        if not path.exists() or path.stat().st_size < _WATCHDOG_MAX_BYTES:
            return
        for index in range(_WATCHDOG_BACKUP_COUNT - 1, 0, -1):
            older = path.with_name(f"{path.name}.{index}")
            rolled = path.with_name(f"{path.name}.{index + 1}")
            if older.exists():
                os.replace(older, rolled)
        os.replace(path, path.with_name(f"{path.name}.1"))
    except OSError:
        pass


def _dump_thread_stacks(path: Path) -> None:
    """把全线程调用栈追加写进看门狗日志（独立函数便于测试直调）。"""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        _rotate_watchdog_if_oversized(path)
        with path.open("a", encoding="utf-8") as handle:
            faulthandler.dump_traceback(file=handle, all_threads=True)
            handle.write("[watchdog] --- thread dump above ---\n")
            handle.flush()
    except OSError:
        pass  # 日志写不进去不能把看门狗线程打死


def _start_thread_watchdog(data_dir: Path) -> None:
    """线程看门狗（T1 诊断）：每 60s 把全线程调用栈追加进 ``logs/watchdog.log``。

    服务僵死时栈转储直接落数据目录日志文件，不再依赖 Electron 把 stderr 转进
    主进程 console（那边不落盘）；线程是 daemon，进程退出即随主进程消失。
    """
    path = data_dir / "logs" / "watchdog.log"

    def _dump() -> None:
        import time as _time

        while True:
            _time.sleep(60)
            _dump_thread_stacks(path)

    threading.Thread(target=_dump, name="thread-watchdog", daemon=True).start()


def _configure_analysis_gate(settings: dict[str, str]) -> None:
    """启动期按设置配置重分析并发闸；改动设置后重启服务生效。"""
    from dramaclip.flows.analysis import configure_analysis_gate

    configure_analysis_gate(settings.get("hardware.analysis_parallel"))


def _auto_resume_exports(context: AppContext, settings: dict[str, str]) -> None:
    """断点续跑（job 级 checkpoint）：被中断的导出自动回队。

    旁白走内容寻址缓存、已渲片段有 `.sig`，重跑只补没做完的部分；用户自己
    失败/取消的活不在判据里（见 flows/resume 的判据说明）。
    """
    if not config.get_bool(settings, "export.auto_resume"):
        return
    # 重试语义只有一份（api/export.retry：守卫/CAS 复位/投递回滚），由装配层接给
    # 流程层——不能让 flows 反向 import api（2026-12-09 审查 §4-P1-2）。
    from dramaclip.api import export as export_api

    summary = resume_flow.resume_interrupted_exports(
        context,
        retry_export=lambda export_id: export_api.retry(context, {"export_id": export_id}),
    )
    if summary["resumed"] or summary["skipped"]:
        print(
            f"[startup] 断点续跑：续跑 {len(summary['resumed'])} 条，"
            f"跳过 {len(summary['skipped'])} 条"
        )


def _purge_trash(trash_dir: Path, *, keep_days: int) -> None:
    """回收站按目录日期轮转：早于 keep_days 天的日期目录整目录删除。"""
    import time

    try:
        cutoff = time.time() - keep_days * 86400
        removed = 0
        for entry in trash_dir.iterdir():
            try:
                if entry.is_dir() and entry.stat().st_mtime < cutoff:
                    shutil.rmtree(entry, ignore_errors=True)
                    removed += 1
            except OSError:
                continue  # 单目录失败不挡其他目录与启动
        if removed:
            print(f"[trash] 回收站轮转：清理 {removed} 个超过 {keep_days} 天的目录")
    except OSError:
        pass  # 回收站不存在（从未删除过成片）= 正常


def _is_light_query(method: str) -> bool:
    """轻量查询走专用小池：只为「纯读且快」的方法保一条不被长任务饿死的通道。

    判据只有显式清单——2026-11-26 之前按 jobs./system./models. 前缀兜底，把写方法
    送进只读连接（结算 CSV 导入必失败），也让写操作占了查询通道。宁可新方法先排队
    在工作池（可写、安全），也不要凭命名猜副作用。
    """
    return method in EXPLICIT_LIGHT_QUERIES


_WAL_CHECK_INTERVAL_S = 300  # 5 分钟查一次：无任务时 checkpoint，每日 ANALYZE


def _wal_maintenance(conn: sqlite3.Connection, job_store: jobs.JobStore) -> None:
    """WAL 定期维护：空闲 checkpoint(TRUNCATE) + 每日 ANALYZE。

    WAL 只增不清时几百 MB 膨胀会让读也变慢（Python 层锁分离了但文件系统
    层没分离）。checkpoint 必须在无写事务时做（TRUNCATE 要独占写锁），所以
    挂在「无在跑任务」的窗口上。ANALYZE 更新查询计划统计，删过大量行后
    不做会走错索引。
    """
    import time as _time

    last_analyze = 0.0
    while True:
        _time.sleep(_WAL_CHECK_INTERVAL_S)
        try:
            active = conn.execute(
                "SELECT COUNT(*) FROM jobs WHERE status IN ('running', 'pending')"
            ).fetchone()
            if active is not None and int(active[0]) > 0:
                continue  # 有任务在跑：checkpoint 会等写锁，反而添堵
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            now = _time.monotonic()
            if now - last_analyze > 86400:  # 每日一次
                conn.execute("ANALYZE")
                last_analyze = now
        except sqlite3.Error:
            continue  # 维护失败不挡服务：下轮再试


def _start_warmers(
    data_dir: Path, conn: sqlite3.Connection, job_store: jobs.JobStore
) -> None:
    """启动后台维护/预热线程：WAL 维护、GPU、模型缓存、本地运行环境。"""
    threading.Thread(
        target=_wal_maintenance,
        args=(conn, job_store),
        name="wal-maintenance",
        daemon=True,
    ).start()
    gpu.prefetch()  # GPU 探测慢（nvidia-smi），启动即后台预热，health 不阻塞
    # 模型库状态/体积缓存预热（同 gpu.prefetch 模式）：placement 树首触扫描在冷盘
    # 环境是十秒级（真机 2026-10-19），不预热则引擎中心首开必等一次
    threading.Thread(
        target=registry.warm_caches,
        args=(data_dir / "models",),
        name="model-warm",
        daemon=True,
    ).start()


@dataclass(frozen=True)
class _Bootstrap:
    settings: dict[str, str]
    job_store: jobs.JobStore
    interrupted: int
    stale_episodes: int
    stale_exports: int
    retired_state: dict[str, int]


def _seed_bundled_runtimes(data_dir: Path) -> list[str]:
    """把安装包随带的 CPU 基础版运行时落到数据目录；已装变体保持不动。

    仅打包版（PyInstaller ``sys.frozen``）执行：源码/测试进程不消费
    ``resources/runtimes``，避免临时数据目录被安装包归档污染或拖慢测试。
    """
    if not getattr(sys, "frozen", False):
        return []
    from dramaclip.infra.model_manager import runtime_manifest

    seeded: list[str] = []
    for component in runtime_manifest.COMPONENTS:
        try:
            result = runtime_manifest.ensure_bundled(data_dir, component)
        except Exception as exc:  # noqa: BLE001 - 内置包损坏不阻塞启动，可在界面重装
            print(f"[startup] 内置 {component} CPU 基础版落盘失败：{exc}")
            continue
        if result is not None:
            seeded.append(f"{component}/{result['variant']}")
    return seeded


def _bootstrap_runtime(data_dir: Path, conn: sqlite3.Connection) -> _Bootstrap:
    """启动恢复与运行时装配；顺序与日志保持原 run() 语义。"""
    # 上次会话的视觉轨子进程若还活着，先收走再干活：孤儿会一直占着显存。
    reaped = process_guard.reap_orphans(llama_device.server_exe(data_dir))
    if reaped:
        print(f"[startup] 清扫上次会话残留的视觉轨进程：{reaped} 个")
    seeded = _seed_bundled_runtimes(data_dir)
    if seeded:
        print(f"[startup] 已落盘安装包内置 CPU 运行时：{'、'.join(seeded)}")
    settings = config.load(conn)
    # 启用中云端配置重镜像到 settings，避免引擎中心与出片读取两本账。
    from dramaclip.api.engine_configs import remirror_enabled

    healed = remirror_enabled(conn, settings)
    if healed:
        print(f"[startup] 云端配置镜像自愈：{healed} 个键重新同步")
    metrics.rotate(data_dir)
    job_store = jobs.JobStore(conn, metrics_path=metrics.metrics_path(data_dir))
    interrupted = job_store.sweep_interrupted()
    stale_episodes = episodes_repo.reset_stale_analyzing(conn)
    stale_exports = exports_repo.reset_stale_pending(conn)
    stale_projects = projects_repo.reset_stale_analyzing(conn)
    if interrupted or stale_episodes or stale_exports or stale_projects:
        print(
            f"[startup] 清扫上次会话残留：中断任务 {interrupted} 个，"
            f"分析中集 {stale_episodes} 个，未完成导出 {stale_exports} 个，"
            f"分析中项目 {stale_projects} 个"
        )
    # 旧资产退位恢复必须排在模型预热之前。
    retired_state = models_api.recover_retired_assets(data_dir / "models")
    if retired_state["restored"] or retired_state["pending"]:
        restored = retired_state["restored"]
        pending = retired_state["pending"]
        print(
            f"[startup] 上次强制重新下载被中断：{restored} 项旧资产已请回原位，"
            f"{pending} 项仍在暂存位"
        )
    _purge_trash(data_dir / ".trash", keep_days=30)
    llm_pruned = llm_trace.prune_traces(data_dir / "logs" / "llm")
    if llm_pruned:
        print(f"[startup] LLM trace 轮转：清理 {llm_pruned} 个超期往返留痕")
    tools_pruned = tools_api.purge_tool_outputs(data_dir)
    if tools_pruned:
        print(f"[startup] 工具产物轮转：清理 {tools_pruned} 个超期/超额产物")
    _start_warmers(data_dir, conn, job_store)
    return _Bootstrap(
        settings=settings,
        job_store=job_store,
        interrupted=interrupted,
        stale_episodes=stale_episodes,
        stale_exports=stale_exports,
        retired_state=retired_state,
    )


class ServiceApp:
    """单实例服务。run() 阻塞直到 shutdown/EOF/SIGTERM，返回进程退出码。"""

    def __init__(
        self, address: str, token: str, data_dir_env: dict[str, str] | None = None
    ) -> None:
        self._address = address
        self._token = token
        self._data_dir_env = data_dir_env
        self._stop = threading.Event()
        self._connection: ServiceConnection | None = None
        # 同键并发合流（A0-2 削峰）：只对 EXPLICIT_LIGHT_QUERIES 里的纯读方法生效。
        self._singleflight: SingleFlight[RpcResponse] = SingleFlight()
        # 执行池配额（A0-5 背压）：acquire 失败即 busy，不为排队无限兜底。
        self._query_slots = threading.BoundedSemaphore(QUERY_CAPACITY)
        self._rpc_slots = threading.BoundedSemaphore(RPC_CAPACITY)
        self._dispatcher: RpcDispatcher | None = None

    def run(self) -> int:
        data_dir = paths.resolve_data_dir(self._data_dir_env)
        log_file = logging_setup.setup_file_logging(data_dir / "logs")
        if log_file is not None:
            print(f"[logging] 服务日志: {log_file}")
        # 日志先挂再动库；横幅进日志：只发 backend.log 也带得上环境与启动失败原因
        logging.getLogger(__name__).info(
            "服务启动 v%s | 数据目录 %s | 平台 %s", __version__, data_dir, sys.platform)
        conn = _open_db(data_dir)
        try:
            backup.backup_database(paths.db_path(data_dir), pending=db.migrations_pending(conn))
        except (OSError, sqlite3.Error) as exc:  # 备份失败不阻塞启动
            logging.getLogger(__name__).warning("[backup] 备份失败: %s", exc)
        db.migrate(conn)
        bootstrap = _bootstrap_runtime(data_dir, conn)
        settings = bootstrap.settings
        job_store = bootstrap.job_store
        interrupted = bootstrap.interrupted
        stale_episodes = bootstrap.stale_episodes
        stale_exports = bootstrap.stale_exports
        retired_state = bootstrap.retired_state

        notifier = Notifier(self._send)
        job_store.set_on_change(notifier.job_changed)
        work_dir = data_dir / "cache" / "analysis"
        work_dir.mkdir(parents=True, exist_ok=True)
        # 三个池各管一摊，互不借线程（2026-12-04 分池）。
        workers = config.get_int(settings, "hardware.max_parallel_jobs") + 2
        job_executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="job")
        rpc_executor = ThreadPoolExecutor(max_workers=RPC_WORKERS, thread_name_prefix="rpc")
        query_executor = ThreadPoolExecutor(
            max_workers=QUERY_WORKERS, thread_name_prefix="rpc-query"
        )

        _configure_analysis_gate(settings)
        _start_thread_watchdog(data_dir)
        context = AppContext(
            conn=conn,
            settings=settings,
            notifier=notifier,
            executor=job_executor,
            job_store=job_store,
            analysis_runtime=AnalysisRuntime(settings, data_dir / "models", data_dir),
            work_dir=work_dir,
            data_dir=data_dir,
        )
        # 音色库两件启动活（0.2.8 A-M1/A-M4）：把旧设置回填成卡、上架内置卡。
        # 放在建 router 之前：列表接口一开就该看见内置卡；失败只留 warn，不挡启动。
        _bootstrap_voices(context)
        router = build_router(context, self._shutdown)
        # 读写分离：轻量查询走独立只读连接，避开写进度时的连接锁。
        read_context, read_conn = _open_read_context(context, data_dir)
        read_router = build_router(read_context, self._shutdown)
        self._dispatcher_for(router, read_router, rpc_executor, query_executor)
        # Agent 网关与桌面 IPC 共用同一个 dispatcher/执行池。自动导出步骤需要
        # AppContext（仓储、音色预检、export.submit），在此绑定为批次执行器注入，
        # 网关 HTTP 层不直接碰数据库，也不另写一套导出软闸。
        from dramaclip.flows import auto_export as auto_export_flow

        def _auto_exporter(
            project_id: str, batch_id: str, max_exports: int
        ) -> dict[str, Any]:
            return auto_export_flow.run_auto_export_for_batch(
                context, project_id, batch_id, max_exports=max_exports
            )

        gateway = AgentGateway(
            conn,
            trace_dir=llm_trace_dir(context),
            dispatcher_provider=lambda: self._dispatcher,
            auto_exporter=_auto_exporter,
        )
        context.gateway = gateway
        if (state := gateway.sync(settings)) is not None:
            print(f"[agent-gateway] {state}")
        _auto_resume_exports(context, settings)
        # 导入即走持久链的后台对账器；总开关关闭时空转轮询不推进任何链，线程随进程退出。
        from dramaclip.api.chain_daemon import ChainReconcileDaemon

        chain_daemon = ChainReconcileDaemon(context)
        chain_daemon.start()
        self._install_signal_handlers()
        try:
            self._serve(router, read_router, rpc_executor, query_executor)
            if retired_state["restored"] or retired_state["pending"]:
                retired_note = (
                    f"、{retired_state['restored']} 项旧模型资产已请回原位"
                    if retired_state["restored"]
                    else ""
                )
                if retired_state["pending"]:
                    retired_note += (
                        f"；另有 {retired_state['pending']} 项旧资产仍在暂存位"
                        "（重启再试一次，或到模型目录手动改回原名）"
                    )
                notifier.log(
                    "warn",
                    "上次强制重新下载被中断，旧资产未及还原，现已按退位账处理"
                    f"{retired_note}。模型可照常使用，仍要重下请再点「强制重新下载」",
                )
            if interrupted or stale_episodes or stale_exports:
                notifier.log(
                    "warn",
                    "恢复上次会话："
                    f"{interrupted} 个中断任务、{stale_episodes} 个分析中集、"
                    f"{stale_exports} 个未完成导出已复位",
                )
            while not self._stop.is_set():
                self._stop.wait(_STOP_POLL_SECONDS)
        finally:
            chain_daemon.stop()
            rpc_executor.shutdown(wait=True)
            job_executor.shutdown(wait=True)
            gateway.stop()
            if self._connection is not None:
                self._connection.close()
            read_conn.close()
            conn.close()
        return 0

    def _serve(
        self,
        router: Router,
        read_router: Router,
        rpc_executor: ThreadPoolExecutor,
        query_executor: ThreadPoolExecutor,
    ) -> None:
        import logging as _lm
        _lm.getLogger("dramaclip.ipc").info("服务进入 _serve：addr=%s", self._address)
        self._connection = ServiceConnection(
            self._address,
            on_message=lambda payload: self._on_message(
                payload, router, read_router, rpc_executor, query_executor
            ),
            on_disconnect=self._shutdown,
        )
        self._connection.send(self._hello_payload())
        try:
            self._connection.wait_for_hello_ack(PROTOCOL_VERSION, timeout_s=10.0)
        except HandshakeError as exc:
            _lm.getLogger("dramaclip.ipc").error("握手失败: %s", exc)
            self._shutdown()
            return
        self._connection.start_reader()

    def _hello_payload(self) -> dict[str, Any]:
        return {
            "type": "hello",
            "token": self._token,
            "service_version": __version__,
            "protocol_version": PROTOCOL_VERSION,
        }

    def _send(self, payload: dict[str, Any]) -> None:
        if self._connection is None:
            return
        try:
            self._connection.send(payload)
        except (OSError, ValueError):
            self._shutdown()  # 下行失败视为连接已死，退出由主进程重新拉起

    def _dispatcher_for(
        self,
        router: Router,
        read_router: Router,
        rpc_executor: ThreadPoolExecutor,
        query_executor: ThreadPoolExecutor,
    ) -> RpcDispatcher:
        if self._dispatcher is None:
            self._dispatcher = RpcDispatcher(
                router,
                read_router,
                rpc_executor,
                query_executor,
                light_query=_is_light_query,
                query_slots=self._query_slots,
                rpc_slots=self._rpc_slots,
                singleflight=self._singleflight,
            )
        return self._dispatcher

    def _on_message(
        self,
        payload: dict[str, Any],
        router: Router,
        read_router: Router,
        rpc_executor: ThreadPoolExecutor,
        query_executor: ThreadPoolExecutor,
    ) -> None:
        if payload.get("type") == "hello-ack":
            return  # 主进程对握手的确认
        if not isinstance(payload.get("method"), str):
            self._send(error_response(None, PARSE_ERROR, "缺少 method 字段").model_dump())
            return
        try:
            request = RpcRequest.model_validate(payload)
        except ValueError as exc:
            self._send(error_response(None, PARSE_ERROR, f"请求解析失败: {exc}").model_dump())
            return
        if request.method == "system.ping":
            # 心跳快路径：读线程内联执行。RPC 池被重活占满时若 ping 也排队，
            # Electron 会因心跳饿死判失联并 kill 本进程（真实事故）。
            self._send(router.dispatch(request).model_dump(exclude_none=True))
            return
        dispatcher = self._dispatcher_for(router, read_router, rpc_executor, query_executor)
        try:
            dispatcher.submit(request, self._deliver)
        except RpcDispatchBusy as exc:
            self._send(busy_response(request, exc))

    def _dispatch_and_reply(
        self,
        router: Router,
        request: RpcRequest,
        submitted_at: float | None = None,
        slots: threading.BoundedSemaphore | None = None,
    ) -> None:
        """兼容既有测试/诊断入口；生产 IPC 走 ``RpcDispatcher.submit``。"""
        response = execute_request(
            router,
            request,
            light_query=_is_light_query,
            singleflight=self._singleflight,
            slots=slots,
            submitted_at=submitted_at,
        )
        self._deliver(response)

    def _deliver(self, response: RpcResponse) -> None:
        connection = self._connection
        if connection is None:
            return
        try:
            # 响应走直连而非 _send：_send 会把超限 ValueError 当连接死亡触发
            # _shutdown——单条响应超 16MB（大剧全量 analysis.results）是数据
            # 问题不是连接问题，一次查询杀掉整个服务、在跑作业陪葬是炸弹。
            connection.send(response.model_dump(exclude_none=True))
        except ValueError:
            self._send(
                error_response(
                    response.id,
                    INTERNAL_ERROR,
                    "响应超过 16MB 传输上限，请缩小查询范围（如按集分页）后重试",
                ).model_dump(exclude_none=True)
            )
        except OSError:
            self._shutdown()  # 下行失败视为连接已死，退出由主进程重新拉起

    def _shutdown(self) -> None:
        self._stop.set()

    def _install_signal_handlers(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_args: self._shutdown())
