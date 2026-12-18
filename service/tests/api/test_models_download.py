"""api/models.download 的任务生命周期：`model_download` 必须**建在 running 上**。

看门狗收尾只认 running：停在 pending 的任务下载成功也无人回写，队列页永远显示「下载中」；
崩溃残留另由启动清扫复位（见 `infra/jobs.py::sweep_interrupted`）。下载器全程打桩，不触网。
"""

from __future__ import annotations

import importlib
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace

import pytest

from dramaclip.api import models as models_api
from dramaclip.infra import jobs as jobs_mod
from dramaclip.infra.model_manager import downloader, registry
from dramaclip.transport.notify import Notifier

_MODEL_ID = "audiocpp-moss-asr"


class _StubDownload:
    """下载替身：记下调用参数，完成时机（on_done）由测试自己按；并登记看门狗线程。

    必须登记而不是按线程名去 enumerate 找：本文件的用例都会起一条 `dl-watch-*`，
    按名字找会 join 到**别的用例**留下的、还阻塞在自己 done_event 上的僵尸线程。
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.on_done = threading.Event()
        self.cancel: threading.Event | None = None
        self.watchdogs: list[threading.Thread] = []

    def __call__(
        self,
        spec: object,
        models_dir: Path,
        notifier: Notifier,
        cancel: threading.Event,
        on_done: threading.Event,
        **kwargs: object,
    ) -> None:
        self.calls.append({"spec": spec, "models_dir": models_dir, "cancel": cancel, **kwargs})
        self.cancel = cancel
        self.on_done = on_done


def _context(memory_db: sqlite3.Connection, tmp_path: Path) -> SimpleNamespace:
    """models.download 用到的最小上下文：job_store + 取消事件表 + 通知器。"""
    return SimpleNamespace(
        conn=memory_db,
        data_dir=tmp_path,
        settings={},
        job_store=jobs_mod.JobStore(memory_db),
        cancel_events={},
        notifier=Notifier(lambda _m: None),
    )


@pytest.fixture
def stub_download(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Iterator[_StubDownload]:
    stub = _StubDownload()
    monkeypatch.setattr(downloader, "download_in_background", stub)
    yield stub
    # 每个用例都会经 _download 起一条真看门狗线程，阻塞在 done_event 上。
    # 收尾统一放行并 join，否则僵尸线程会带着自己的连接活到下一个用例。
    stub.on_done.set()
    for watchdog in stub.watchdogs:
        watchdog.join(5.0)


def _download(
    context: SimpleNamespace, stub: _StubDownload, model_id: str = _MODEL_ID
) -> str:
    """返回 job_id，顺带登记本次起的看门狗线程。

    看门狗是 api/models.py 内部起的，起线程发生在 download() 返回之前，
    所以调用前后各取一次线程快照即可精确拿到本次那一条。
    """
    before = {t.name for t in threading.enumerate()}
    try:
        job_id = str(models_api.download(context, {"model_id": model_id})["job_id"])
    finally:
        # 无论成功还是断言失败都要登记：漏登记的看门狗会带着已关闭的连接活到下一个用例。
        stub.watchdogs.extend(
            t
            for t in threading.enumerate()
            if t.name not in before and t.name.startswith("dl-watch-")
        )
    return job_id


def test_download_creates_job_in_running_state(
    memory_db: sqlite3.Connection, tmp_path: Path, stub_download: _StubDownload
) -> None:
    """核心守卫：任务建出来就是 running，不是 pending。

    看门狗的回写条件只认 running：停在 pending 的任务下载成功也无人收尾，队列页永远
    显示「下载中」。崩溃残留另由启动清扫复位（sweep_interrupted）。
    """
    context = _context(memory_db, tmp_path)

    job_id = _download(context, stub_download)

    job = context.job_store.get(job_id)
    assert job is not None
    assert job["type"] == "model_download"
    assert job["ref_id"] == _MODEL_ID
    assert (
        job["status"] == jobs_mod.STATUS_RUNNING
    ), "model_download 必须建在 running 上，否则下载完成后永远停在 pending 且重启清不掉"
    # 取消入口同时注册：jobs.cancel 只有拿到事件才敢回 cancelling=true
    assert job_id in context.cancel_events
    assert context.cancel_events[job_id] is stub_download.cancel


def test_watchdog_completes_running_job_on_download_done(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    stub_download: _StubDownload,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """先 join 再读库：测试与真实服务共用同一条 sqlite 连接，而
    check_same_thread=False 只放宽线程归属断言、不提供并发安全，
    看门狗写库时主线程并发读会抛 InterfaceError。
    """
    monkeypatch.setattr(models_api, "_verify_landing", lambda *_args: (True, ""))
    monkeypatch.setattr(models_api, "_auto_selftest", lambda *_args: None)
    context = _context(memory_db, tmp_path)
    job_id = _download(context, stub_download)
    assert len(stub_download.watchdogs) == 1

    stub_download.on_done.set()
    stub_download.watchdogs[0].join(5.0)

    job = context.job_store.get(job_id)
    assert job is not None
    assert job["status"] == "completed"
    assert context.cancel_events == {}, "收尾必须回收取消事件，否则 cancel_events 无界增长"


def test_sweep_interrupted_fails_crashed_download(
    memory_db: sqlite3.Connection, tmp_path: Path, stub_download: _StubDownload
) -> None:
    """崩溃重入：running 的下载任务必须被启动清扫判为失败（而不是继续显示「下载中」）。"""
    context = _context(memory_db, tmp_path)
    job_id = _download(context, stub_download)

    assert context.job_store.sweep_interrupted() == 1

    job = context.job_store.get(job_id)
    assert job is not None
    assert job["status"] == "failed"
    # 装测实锤（2026-11-17）：下载类「服务中断」必须附断点提示——重试不是
    # 从头再来（.incomplete 半成品跨任务保留），话术要把这件事说给用户
    assert job["error"] == "服务中断（下载断点已保留，重试将从断点续传）"


def test_download_rejects_a_model_without_any_source(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    stub_download: _StubDownload,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """没有下载源还点下载：明确拒绝并指向「导入」，而不是拼出一个坏 URL。

    清单里没有无源行，所以按替身注入一只：判据要跟着 ``ModelSpec.sources()``
    这条类型契约走，不能钉在某一行资产上。
    """
    from dramaclip.infra.model_manager.registry import ModelSpec
    from dramaclip.transport.rpc import RpcDomainError

    sourceless = ModelSpec(
        model_id="manual-only",
        kind="tts",
        engine="kokoro",
        repo_id="",
        placement="tts/manual-only",
        name="只能手工导入的模型",
    )
    monkeypatch.setattr(downloader, "spec_by_id", lambda _model_id: sourceless)
    context = _context(memory_db, tmp_path)

    with pytest.raises(RpcDomainError) as exc:
        _download(context, stub_download, "manual-only")
    assert "导入" in str(exc.value)
    assert stub_download.calls == [], "无源模型不得走到下载器"


def test_download_never_touches_the_network(
    memory_db: sqlite3.Connection, tmp_path: Path, stub_download: _StubDownload
) -> None:
    """守卫守卫本身：整条路只走替身，且带上了源与端点参数。"""
    context = _context(memory_db, tmp_path)

    _download(context, stub_download)

    assert len(stub_download.calls) == 1
    call = stub_download.calls[0]
    assert call["source"] == "auto"
    assert isinstance(call["endpoints"], dict)
    assert str(tmp_path / "models") in str(call["models_dir"])


# ---------------------------------------------------------------- P3：编排闸与结局收尾


def test_second_download_is_rejected_while_one_is_active(
    memory_db: sqlite3.Connection, tmp_path: Path, stub_download: _StubDownload
) -> None:
    """串行队列（默认 1）：多件大模型同时下会互相抢带宽，ETA 全部失真。"""
    from dramaclip.transport.rpc import RpcDomainError

    context = _context(memory_db, tmp_path)
    _download(context, stub_download)

    with pytest.raises(RpcDomainError, match="已有下载任务进行中"):
        _download(context, stub_download, "audiocpp-ace-step")
    assert len(stub_download.calls) == 1, "被闸住的那件不许起下载线程"


def test_disk_budget_blocks_before_starting(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    stub_download: _StubDownload,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """下载中途爆盘留下的是半成品和难懂的 OSError——预算在起线程之前拦。"""
    from types import SimpleNamespace

    from dramaclip.transport.rpc import RpcDomainError

    context = _context(memory_db, tmp_path)
    monkeypatch.setattr(
        models_api.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=10 * 1024 * 1024, total=0, used=0),
    )
    with pytest.raises(RpcDomainError, match="磁盘空间不足"):
        _download(context, stub_download)
    assert stub_download.calls == []

    # 余量充足：同一只替身正常放行（1.25 倍余量后仍够）
    monkeypatch.setattr(
        models_api.shutil,
        "disk_usage",
        lambda _path: SimpleNamespace(free=10 * 1024**3, total=0, used=0),
    )
    job_id = _download(context, stub_download)
    assert context.job_store.get(job_id) is not None


class _OutcomeDownload:
    """下载替身：按给定结局回报 on_result 后立即置位 on_done。"""

    def __init__(self, status: str, message: str) -> None:
        self.status, self.message = status, message

    def __call__(
        self,
        spec: object,
        models_dir: Path,
        notifier: Notifier,
        cancel: threading.Event,
        on_done: threading.Event,
        **kwargs: object,
    ) -> None:
        on_result = kwargs.get("on_result")
        assert callable(on_result), "api 必须挂 on_result，否则失败会被收成 completed"
        on_result(self.status, self.message)
        on_done.set()


def _download_and_join(context: SimpleNamespace, model_id: str = _MODEL_ID) -> str:
    before = {t.name for t in threading.enumerate()}
    job_id = str(models_api.download(context, {"model_id": model_id})["job_id"])
    for thread in threading.enumerate():
        if thread.name not in before and thread.name.startswith("dl-watch-"):
            thread.join(5.0)
    return job_id


def test_watchdog_marks_failed_with_classified_reason(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """失败必须收成 failed 并带上分类后的原因——队列页不许对坏下载报「已完成」。"""
    reason = "网络超时或连接被断——稍后重试，或在下载气泡里换个源"
    monkeypatch.setattr(downloader, "download_in_background", _OutcomeDownload("failed", reason))
    context = _context(memory_db, tmp_path)

    job_id = _download_and_join(context)

    job = context.job_store.get(job_id)
    assert job is not None
    assert job["status"] == "failed"
    assert job["error"] == reason
    assert context.cancel_events == {}, "失败收尾也要回收取消事件"


def test_watchdog_marks_cancelled(
    memory_db: sqlite3.Connection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        downloader, "download_in_background", _OutcomeDownload("cancelled", "已取消")
    )
    context = _context(memory_db, tmp_path)

    job_id = _download_and_join(context)

    job = context.job_store.get(job_id)
    assert job is not None
    assert job["status"] == "cancelled"


def test_failure_with_origin_points_at_the_innermost_frame(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """无上下文报错（'NoneType' object is not subscriptable 一类）必须可回溯到行。

    判据是「帧的文件路径里有 dramaclip」——仓库目录名不含它时（导出树、别的盘位）
    测试文件自己那一帧不算出处，所以从一个带这个名字的临时包里抛，不依赖仓库放在哪。
    """
    package = tmp_path / "dc_dramaclip_probe"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "boom.py").write_text(
        "def raise_deep():\n    raise TypeError('something broke')\n", encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    boom = importlib.import_module("dc_dramaclip_probe.boom")

    try:
        boom.raise_deep()
    except TypeError as exc:
        message = models_api._failure_with_origin(exc)
    assert message.startswith("something broke"), message
    assert "boom.py" in message and "raise_deep" in message, message


def test_failure_with_origin_keeps_message_without_frames() -> None:
    """过滤后没有本仓库帧就原样返回，不硬造出处。"""
    exc = ValueError("plain")
    assert models_api._failure_with_origin(exc) == "plain"


# ---- force 先建后换（R0-1，2026-12-05）：旧资产退位暂存，成功才替换，失败请回原位 ----


class _ForceDownload:
    """force 重下的下载替身：`finish()` 由测试控制结局与时机，`rebuild` 模拟下载器重建资产。

    与 `_StubDownload` 的差别：force 用例需要「下载进行中」与「结局回报」两个可编程
    阶段——`on_result` 必须在 `on_done.set()` 之前调用（看门狗醒后读 outcome）。
    """

    def __init__(self) -> None:
        self.calls: list[dict[str, object]] = []
        self.on_done = threading.Event()
        self.cancel: threading.Event | None = None
        self.on_result: object | None = None

    def __call__(
        self,
        spec: object,
        models_dir: Path,
        notifier: object,
        cancel: threading.Event,
        on_done: threading.Event,
        **kwargs: object,
    ) -> None:
        self.calls.append({"spec": spec, "models_dir": models_dir, "cancel": cancel})
        self.cancel = cancel
        self.on_result = kwargs.get("on_result")
        self.on_done = on_done

    def finish(
        self,
        status: str = "done",
        message: str = "",
        rebuild: Path | None = None,
    ) -> None:
        """回报结局并放行看门狗；rebuild 指定路径时先模拟下载器把新资产写到原位。"""
        if rebuild is not None:
            rebuild.mkdir(parents=True, exist_ok=True)
            target = rebuild / _WEIGHTS
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"new-weights")
        result = self.on_result
        assert callable(result)
        result(status, message)
        self.on_done.set()


@pytest.fixture
def force_download(monkeypatch: pytest.MonkeyPatch) -> Iterator[_ForceDownload]:
    stub = _ForceDownload()
    monkeypatch.setattr(downloader, "download_in_background", stub)
    yield stub
    stub.on_done.set()


_WEIGHTS = Path("MOSS-Transcribe-Diarize-GGUF/moss-transcribe-diarize-bf16.gguf")


def _install_companions(models_dir: Path) -> None:
    """候选按组合登记后，夹具也必须把伴随模型放齐。"""
    spec = downloader.spec_by_id(_MODEL_ID)
    assert spec is not None
    for need in registry.required_specs(spec):
        base = models_dir / need.placement
        base.mkdir(parents=True, exist_ok=True)
        (base / "model.gguf").write_bytes(b"x")


def _install_old_assets(models_dir: Path) -> tuple[Path, bytes]:
    """造一个 detect_status 认可的 audio.cpp GGUF 资产（placement 下有 GGUF 权重）。"""
    base = models_dir / "asr/audiocpp/moss_transcribe_diarize"
    (base / _WEIGHTS).parent.mkdir(parents=True)
    weights = b"old-weights"
    (base / _WEIGHTS).write_bytes(weights)
    _install_companions(models_dir)
    return base, weights


def _force_download(context: SimpleNamespace, stub: _ForceDownload) -> str:
    before = {t.name for t in threading.enumerate()}
    job_id = str(
        models_api.download(
            context, {"model_id": _MODEL_ID, "force": True}
        )["job_id"]
    )
    stub.watchdogs_force = [  # type: ignore[attr-defined]
        t
        for t in threading.enumerate()
        if t.name not in before and t.name.startswith("dl-watch-")
    ]
    return job_id


def _wait_watchdog(stub: _ForceDownload) -> None:
    dogs = getattr(stub, "watchdogs_force", [])
    for watchdog in dogs:
        watchdog.join(5.0)


def test_force_never_deletes_old_assets_while_downloading(
    memory_db: sqlite3.Connection, tmp_path: Path, force_download: _ForceDownload
) -> None:
    """force 下载进行中：旧资产只是**改名退位**，一个字节都还在——不许先删后下。"""
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    snapshot, weights = _install_old_assets(models_dir)
    cache_root = snapshot

    job_id = _force_download(context, force_download)
    try:
        assert not snapshot.exists(), "退位后原路径应已让出给新下载"
        backups = list(cache_root.parent.glob("*_backup_*"))
        assert len(backups) == 1, "旧资产应恰有一份改名暂存"
        assert (backups[0] / _WEIGHTS).read_bytes() == weights, (
            "暂存位必须是完整的旧资产字节"
        )
        job = context.job_store.get(job_id)
        assert job is not None and job["status"] == jobs_mod.STATUS_RUNNING
    finally:
        force_download.on_done.set()
        _wait_watchdog(force_download)


def test_force_download_failure_restores_previous_assets(
    memory_db: sqlite3.Connection, tmp_path: Path, force_download: _ForceDownload
) -> None:
    """force 下载失败：旧资产回到原位且字节不变，任务如实 failed——不许让已装模型悬空。"""
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    snapshot, weights = _install_old_assets(models_dir)
    cache_root = snapshot

    job_id = _force_download(context, force_download)
    force_download.finish("failed", "网络中断")
    _wait_watchdog(force_download)

    assert (snapshot / _WEIGHTS).read_bytes() == weights, "失败后旧资产必须回到原位"
    assert not list(cache_root.parent.glob("*_backup_*")), "暂存位应已清空"
    job = context.job_store.get(job_id)
    assert job is not None and job["status"] == "failed"


def test_force_download_cancel_restores_previous_assets(
    memory_db: sqlite3.Connection, tmp_path: Path, force_download: _ForceDownload
) -> None:
    """force 下载取消：与失败同一条还原路径。"""
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    snapshot, weights = _install_old_assets(models_dir)

    job_id = _force_download(context, force_download)
    force_download.finish("cancelled")
    _wait_watchdog(force_download)

    assert (snapshot / _WEIGHTS).read_bytes() == weights
    job = context.job_store.get(job_id)
    assert job is not None and job["status"] == "cancelled"


def test_force_download_success_swaps_and_discards_backup(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    force_download: _ForceDownload,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """force 下载成功：新资产在原位收成 completed，此时才处置暂存位。"""
    monkeypatch.setattr(models_api, "_verify_landing", lambda *_args: (True, ""))
    monkeypatch.setattr(models_api, "_auto_selftest", lambda *_args: None)
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    snapshot, _weights = _install_old_assets(models_dir)
    cache_root = snapshot

    job_id = _force_download(context, force_download)
    force_download.finish("done", rebuild=snapshot)
    _wait_watchdog(force_download)

    assert (snapshot / _WEIGHTS).read_bytes() == b"new-weights", "新资产应已在原位"
    assert not list(cache_root.parent.glob("*_backup_*")), (
        "成功收口后暂存位应已处置"
    )
    job = context.job_store.get(job_id)
    assert job is not None and job["status"] == "completed"


@pytest.mark.parametrize("failure_mode", ["report", "raise"])
def test_force_download_verification_failure_restores_previous_assets(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    force_download: _ForceDownload,
    monkeypatch: pytest.MonkeyPatch,
    failure_mode: str,
) -> None:
    """新资产体检返回失败或体检自身抛错：旧资产都必须恢复，任务如实 failed。"""
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    snapshot, weights = _install_old_assets(models_dir)
    cache_root = snapshot

    if failure_mode == "report":
        monkeypatch.setattr(
            models_api.registry,
            "verify",
            lambda *_args: {
                "ok": False,
                "checks": [{"name": "必需文件", "status": "fail", "detail": "缺 GGUF"}],
            },
        )
    else:
        def _explode(*_args: object) -> dict[str, object]:
            raise RuntimeError("verify boom")

        monkeypatch.setattr(models_api.registry, "verify", _explode)
    selftests: list[bool] = []
    monkeypatch.setattr(
        models_api, "_auto_selftest", lambda *_args: selftests.append(True)
    )

    job_id = _force_download(context, force_download)
    force_download.finish("done", rebuild=snapshot)
    _wait_watchdog(force_download)

    assert (snapshot / _WEIGHTS).read_bytes() == weights, "体检失败后旧资产必须回到原位"
    assert not list(cache_root.parent.glob("*_backup_*")), "暂存位应已清空"
    assert selftests == [], "体检未通过不许跑真加载自检"
    job = context.job_store.get(job_id)
    assert job is not None and job["status"] == "failed"
    expected = "资产体检未通过" if failure_mode == "report" else "体检异常"
    assert expected in str(job["error"])
    assert context.cancel_events == {}


def test_force_success_forgets_external_record_failure_keeps_it(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    force_download: _ForceDownload,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """库外登记：退位阶段**不动账**——成功才按 delete 口径撤登记，失败零恢复动作。"""
    from dramaclip.infra.model_manager import importer

    monkeypatch.setattr(models_api, "_verify_landing", lambda *_args: (True, ""))
    monkeypatch.setattr(models_api, "_auto_selftest", lambda *_args: None)
    context = _context(memory_db, tmp_path)
    models_dir = tmp_path / "models"
    external = tmp_path / "elsewhere" / "moss-asr"
    external.mkdir(parents=True)
    (external / "model.bin").write_bytes(b"external-old")
    importer._upsert_record(
        models_dir,
        {
            "model_id": _MODEL_ID,
            "kind": "asr",
            "engine": "audiocpp",
            "path": str(external),
            "mode": "register",
            "label": "旧导入",
        },
    )

    # 失败路径：登记必须原样保留
    job_id = _force_download(context, force_download)
    force_download.finish("failed", "boom")
    _wait_watchdog(force_download)
    assert [r["path"] for r in importer.records(models_dir)] == [str(external)], (
        "失败时登记不得被动过（退位阶段零账面动作，失败零恢复）"
    )
    assert context.job_store.get(job_id) is not None

    # 成功路径：撤登记，库外文件本体不动
    job_id2 = _force_download(context, force_download)
    force_download.finish("done")
    _wait_watchdog(force_download)
    assert importer.records(models_dir) == [], "成功后应按 delete 口径撤登记"
    assert (external / "model.bin").read_bytes() == b"external-old", "业主文件不动"
    assert context.job_store.get(job_id2) is not None


def test_download_reads_installed_the_moment_the_job_leaves_running(
    memory_db: sqlite3.Connection,
    tmp_path: Path,
    stub_download: _StubDownload,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """作业一离开在跑集，models.list 必须已报「已安装」。

    一键引导就是这样判成败的：轮询在跑集，作业一不在了就按 models.list 裁定。状态缓存
    TTL 60 秒——下载快于 TTL 时缓存里还是下载前的「未安装」；失效要是排在自动自检
    （数秒到分钟级）后面，一次成功的下载会被判成「下载未完成」（2026-12-09 冻结包
    实测：Whisper Small 14 秒下完，清单仍报未安装）。
    """
    spec = downloader.spec_by_id(_MODEL_ID)
    assert spec is not None
    landed = tmp_path / "models" / spec.placement / _WEIGHTS

    def _land(_context: object, models_dir: Path, _spec: object) -> tuple[bool, str]:
        landed.parent.mkdir(parents=True, exist_ok=True)
        landed.write_bytes(b"x")
        _install_companions(models_dir)
        return True, ""

    selftest_running = threading.Event()
    release_selftest = threading.Event()

    def _slow_selftest(*_args: object) -> None:
        selftest_running.set()
        release_selftest.wait(10.0)

    monkeypatch.setattr(models_api, "_verify_landing", _land)
    monkeypatch.setattr(models_api, "_auto_selftest", _slow_selftest)
    monkeypatch.setattr(models_api.registry, "prefetch_sizes", lambda *_args, **_kwargs: None)
    context = _context(memory_db, tmp_path)
    # 下载前界面拉过清单（一键引导动手前就这么查）：缓存里留下「未安装」
    before = {m["model_id"]: m["status"] for m in models_api.list_models(context)}
    assert before[_MODEL_ID] == "not_installed"
    job_id = _download(context, stub_download)

    stub_download.on_done.set()
    try:
        assert selftest_running.wait(5.0), "看门狗没走到自动自检"
        # 此刻作业已收 completed（在跑集里已没有它），自检还在跑
        job = context.job_store.get(job_id)
        assert job is not None and job["status"] == "completed"
        after = {m["model_id"]: m["status"] for m in models_api.list_models(context)}
        assert after[_MODEL_ID] == "installed", (
            "作业已报完成、清单却还报未安装：状态缓存在作业收 completed 之后才失效，"
            "快于缓存 TTL 的下载会被一键引导判成失败"
        )
    finally:
        release_selftest.set()
    stub_download.watchdogs[0].join(5.0)
    assert context.cancel_events == {}
