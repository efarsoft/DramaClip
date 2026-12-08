"""R0-1 真实 Router 写入集成证据（2026-12-05）。

历史缺口（2026-11-30 复核立案）：写方法的池分类只被「分类表测试」钉过，handler 全是
测试桩——没有任何一条测试证明「真实 ``_on_message`` → 真实执行池 → 真实
``build_router`` handler → 真实文件 DB」整链能完成写入。

本文件补这块证据，三个历史事故写方法（结算 CSV 曾被送进只读连接必失败、force 下载
曾先删旧资产、clear 曾冒充写方法进了查询通道）各跑一遍真实链路：

- 装配是真实启动路径的构件：``_open_db``（密钥挂载）+ ``db.migrate``（真实 schema）
  + ``build_router``（全部真实 handler）+ 独立只读连接（真实 ``connect_readonly``）；
- 网络边界单独打桩（downloader），其余零 mock；
- 断言三层：响应无 error；副作用从**独立新连接**读回（写真的落盘了，不是连接内缓存
  假象）；执行期间只读连接上零写语句（写不落只读连接，不只是「分类表说它不该落」）。
"""

from __future__ import annotations

import dataclasses
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dramaclip.api import build_router
from dramaclip.api.context import AppContext
from dramaclip.engines.analysis.runtime import AnalysisRuntime
from dramaclip.infra import config, paths
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.model_manager import downloader
from dramaclip.infra.storage import db
from dramaclip.infra.storage.repos import exports as exports_repo
from dramaclip.service_app import ServiceApp, _open_db, _open_read_db
from dramaclip.transport.notify import Notifier
from dramaclip.transport.rpc import RpcRequest

_MODEL_ID = "faster-whisper-base"


class _NoopDownload:
    """网络边界替身：handler 与任务链路全部真实，只有下载线程不真跑。

    teardown 放行 done_event 并 join 看门狗——挂着的看门狗带着连接活到下个用例
    会污染资源回收（test_models_download 同款纪律）。
    """

    def __init__(self) -> None:
        self.on_done = threading.Event()

    def __call__(
        self,
        spec: object,
        models_dir: Path,
        notifier: object,
        cancel: threading.Event,
        on_done: threading.Event,
        **kwargs: object,
    ) -> None:
        self.on_done = on_done


@pytest.fixture
def noop_download(monkeypatch: pytest.MonkeyPatch) -> Any:
    stub = _NoopDownload()
    monkeypatch.setattr(downloader, "download_in_background", stub)
    yield stub
    stub.on_done.set()
    for thread in threading.enumerate():
        if thread.name.startswith("dl-watch-"):
            thread.join(5.0)


class _ReadonlyProbe:
    """只读探针连接的上下文包装：用 ``with`` 消费，出块即关。"""

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def execute(self, sql: str, *args: Any) -> Any:
        return self._conn.execute(sql, *args)

    def __enter__(self) -> _ReadonlyProbe:
        return self

    def __exit__(self, *exc: object) -> None:
        self._conn.close()


class Harness:
    """真实启动构件的最小装配：够跑真实 Router，不拉起 warmers/看门狗/TCP 监听。"""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.data_dir = tmp_path / "data"
        self.data_dir.mkdir()
        self.conn = _open_db(self.data_dir)
        db.migrate(self.conn)
        self.read_conn = _open_read_db(self.data_dir)
        # 只读连接的 SQL 记录器：写方法执行期间它看到的一切语句都要留下证据。
        self.read_executed: list[str] = []
        original = self.read_conn.execute

        def _record(sql: Any, *args: Any, **kwargs: Any) -> Any:
            self.read_executed.append(" ".join(str(sql).split()).upper()[:120])
            return original(sql, *args, **kwargs)

        monkeypatch.setattr(self.read_conn, "execute", _record)

        self.settings = config.load(self.conn)
        self.job_store = jobs_mod.JobStore(self.conn)
        notifier = Notifier(lambda _m: None)
        work_dir = self.data_dir / "cache" / "analysis"
        work_dir.mkdir(parents=True, exist_ok=True)
        self.job_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="job")
        self.rpc_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="rpc")
        self.query_executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="rpc-query")
        self.context = AppContext(
            conn=self.conn,
            settings=self.settings,
            notifier=notifier,
            executor=self.job_executor,
            job_store=self.job_store,
            analysis_runtime=AnalysisRuntime(
                self.settings, self.data_dir / "models", self.data_dir
            ),
            work_dir=work_dir,
            data_dir=self.data_dir,
        )
        self.router = build_router(self.context, lambda: None)
        read_context = dataclasses.replace(self.context, conn=self.read_conn)
        self.read_router = build_router(read_context, lambda: None)
        self.app = ServiceApp("127.0.0.1:0", "token")
        self.delivered: list[dict] = []
        self.app._connection = SimpleNamespace(send=lambda payload: self.delivered.append(payload))  # type: ignore[assignment]

    def call(self, request_id: str, method: str, params: dict[str, Any]) -> dict[str, Any]:
        """经真实 _on_message → 执行池 → 真实 Router 发一个请求并等回包。"""
        self.delivered.clear()
        request = RpcRequest(id=request_id, method=method, params=params)
        self.app._on_message(  # noqa: SLF001 - 测试目标就是这条私有链路
            request.model_dump(exclude_none=True),
            self.router,
            self.read_router,
            self.rpc_executor,
            self.query_executor,
        )
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline and not self.delivered:
            threading.Event().wait(0.02)
        assert self.delivered, f"{method} 15s 内无回包"
        response = self.delivered[0]
        assert response.get("error") is None, f"{method} 回包带错误: {response['error']}"
        return response["result"]  # type: ignore[return-value]

    def assert_no_writes_on_read_connection(self, method: str) -> None:
        """写不落只读连接：记录里不许出现任何写语句（SELECT/PRAGMA/explain 之外）。"""
        writes = [
            sql
            for sql in self.read_executed
            if sql.startswith(("INSERT", "UPDATE", "DELETE", "CREATE", "DROP", "REPLACE", "ALTER"))
        ]
        assert not writes, f"{method} 执行期间只读连接上出现了写语句: {writes}"

    def fresh_connection(self) -> sqlite3.Connection:
        """独立新连接读同一个 DB 文件：副作用断言不依赖写连接自己的事务视图。

        返回带上下文管理语义的包装：用 ``with`` 块消费，出块即关。"""
        return _ReadonlyProbe(db.connect_readonly(paths.db_path(self.data_dir)))

    def close(self) -> None:
        self.rpc_executor.shutdown(wait=True)
        self.query_executor.shutdown(wait=True)
        self.job_executor.shutdown(wait=True)
        self.read_conn.close()
        self.conn.close()


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    h = Harness(tmp_path, monkeypatch)
    yield h
    h.close()


def test_jobs_clear_finished_via_real_router(harness: Harness) -> None:
    """真实链路清终态任务：响应 ok、副作用落盘、只读连接零写语句。"""
    done_id = harness.job_store.create("export", ref_id="e1")
    harness.job_store.mark_running(done_id)
    harness.job_store.mark_completed(done_id)
    run_id = harness.job_store.create("analysis", ref_id="p1")
    harness.job_store.mark_running(run_id)

    result = harness.call("c1", "jobs.clear_finished", {})

    assert result["deleted"] == 1
    harness.assert_no_writes_on_read_connection("jobs.clear_finished")
    with harness.fresh_connection() as probe:
        remaining = probe.execute("SELECT id FROM jobs").fetchall()
    assert [row[0] for row in remaining] == [run_id], "终态任务被清，在跑任务原样保留"


def test_models_download_via_real_router(
    harness: Harness, noop_download: _NoopDownload
) -> None:
    """真实链路建下载任务：handler 真实执行，任务 running 落库（网络边界单独打桩）。"""
    result = harness.call("c2", "models.download", {"model_id": _MODEL_ID})

    job_id = result["job_id"]
    assert job_id, "响应必须带 job_id"
    harness.assert_no_writes_on_read_connection("models.download")
    with harness.fresh_connection() as probe:
        row = probe.execute(
            "SELECT type, ref_id, status FROM jobs WHERE id = ?", (job_id,)
        ).fetchone()
    assert row is not None, "下载任务必须真实落库（独立连接可见）"
    assert row[0] == "model_download" and row[1] == _MODEL_ID
    assert row[2] == "running", "下载任务必须建在 running（看门狗回写条件）"


def test_settlement_csv_via_real_router(harness: Harness) -> None:
    """真实链路导结算 CSV：曾被送进只读连接必失败的方法，现在整链写入成功。"""
    # 真实 seed：project → plan → export → publish_data（外键链全真，见 001_init 外键）。
    from dramaclip.engines.narration.models import PlanData, TimelineSegment
    from dramaclip.infra.storage.repos import episodes as episodes_repo
    from dramaclip.infra.storage.repos import plans as plans_repo
    from dramaclip.infra.storage.repos import projects as projects_repo

    source = harness.data_dir / "seed-ep1.mp4"
    source.write_bytes(b"x")
    project_id = str(projects_repo.create(harness.conn, "回流剧", str(harness.data_dir))["id"])
    episodes_repo.replace_all(
        harness.conn,
        project_id,
        [{"episode_number": 1, "source_path": str(source), "duration": 120.0}],
    )
    episode_id = str(episodes_repo.list_by_project(harness.conn, project_id)[0]["id"])
    plan_data = PlanData(
        mode="full_narration",
        timeline=[TimelineSegment(episode_id=episode_id, start=0.0, end=10.0, audio="narration")],
    )
    plans_repo.create(
        harness.conn, project_id, "full_narration", [episode_id], plan_data.model_dump(),
        status="ready",
    )
    plan_id = str(plans_repo.list_by_project(harness.conn, project_id)[0]["id"])
    export_id = str(exports_repo.create(harness.conn, project_id, plan_id, "full_narration"))
    exports_repo.set_publish_data(
        harness.conn,
        export_id,
        {"platform": "抖音", "plays": 100, "retention_pct": 50, "video_id": "vid-1"},
    )

    result = harness.call(
        "c3",
        "export.import_settlement_csv",
        {"csv_text": "作品ID,结算金额,发布账号\nvid-1,128.5,主号\n"},
    )

    assert result["matched"] == 1, f"应匹配 1 行: {result}"
    harness.assert_no_writes_on_read_connection("export.import_settlement_csv")
    with harness.fresh_connection() as probe:
        row = probe.execute(
            "SELECT publish_data FROM export_jobs WHERE id = ?", (export_id,)
        ).fetchone()
    import json

    publish = json.loads(row[0]) if row else {}
    assert publish.get("video_id") == "vid-1"
    assert publish.get("settlement_amount") == 128.5, "结算金额必须真实回填落盘"
    assert publish.get("publish_account") == "主号"
