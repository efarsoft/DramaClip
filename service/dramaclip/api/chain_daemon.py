"""自动链后台对账器：周期扫描可推进链并按阶段分派执行器。

设计口径（实施案候选 B）：chain 状态全部持久化，daemon 只是可随时重启的调度器，
不持有「跑到哪一步」的内存真相。单 sidecar 实例内用按链非阻塞锁避免同一链被重叠
tick 并发处理；跨进程 / 与用户 RPC 的竞争由 chain.version CAS 与作业唯一占用兜底。

- analyzing/planning 调 :func:`chain_reconciler.advance_chain`；
- exporting 调 :func:`chain_export_loop.run_export_phase`；
- rendering 的终态守望在后续阶段接入，当前只跳过；
- paused/waiting_human/终态链不在扫描 SQL 内，用户 resume 后自动回到扫描。
"""

from __future__ import annotations

import logging
import threading
from typing import Any

from dramaclip.api import chain_export_loop, chain_reconciler, chain_render_watch
from dramaclip.infra import config
from dramaclip.infra.storage.repos import production_chains as chains
from dramaclip.infra.storage.repos import settings as settings_repo

logger = logging.getLogger("dramaclip.chain_daemon")

DEFAULT_TICK_INTERVAL_S = 15.0
_TICK_LIMIT = 20

# 后台自动推进落入这些状态代表「需要人回来」或「已经跑完」，发一条实时事件供桌面
# 在剧外召回；暂停/终止是用户显式操作，活跃中间态不发，避免每轮 tick 打扰。
_NOTIFY_STATUSES = frozenset(
    {
        chains.STATUS_WAITING_HUMAN,
        chains.STATUS_FAILED_FATAL,
        chains.STATUS_DONE,
    }
)


class ChainReconcileDaemon:
    def __init__(
        self,
        context: Any,
        *,
        interval_s: float = DEFAULT_TICK_INTERVAL_S,
        tick_limit: int = _TICK_LIMIT,
        plan_starter: Any = None,
        exporter: Any = None,
        asr_blocker: Any = None,
    ) -> None:
        self._context = context
        self._interval = max(1.0, float(interval_s))
        self._limit = tick_limit
        self._plan_starter = plan_starter
        self._exporter = exporter
        self._asr_blocker = asr_blocker
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._locks_guard = threading.Lock()
        self._locks: dict[str, threading.Lock] = {}
        self._thread: threading.Thread | None = None

    def _lock_for(self, chain_id: str) -> threading.Lock:
        with self._locks_guard:
            lock = self._locks.get(chain_id)
            if lock is None:
                lock = threading.Lock()
                self._locks[chain_id] = lock
            return lock

    def _process(self, chain: dict[str, Any]) -> None:
        stage = chain.get("stage") or chains.STAGE_ANALYZING
        if stage == chains.STAGE_EXPORTING:
            chain_export_loop.run_export_phase(
                self._context, chain, exporter=self._exporter
            )
        elif stage == chains.STAGE_RENDERING:
            chain_render_watch.run_render_phase(self._context, chain)
        elif stage in (chains.STAGE_ANALYZING, chains.STAGE_PLANNING, ""):
            chain_reconciler.advance_chain(
                self._context,
                chain["id"],
                plan_starter=self._plan_starter,
                asr_blocker=self._asr_blocker,
            )
        # rendering 及未知阶段：终态守望接入前不做写动作。

    def _global_paused(self) -> bool:
        """实时读取全局推进闸；设置表读取异常时不阻断后续调度（同一连接的故障会在扫描处暴露）。"""
        try:
            stored = settings_repo.get_all(self._context.conn)
        except Exception:  # noqa: BLE001 - 门控读取失败退回原调度路径，避免静默停摆
            logger.debug("全局暂停设置读取失败，本轮按未暂停处理", exc_info=True)
            return False
        return config.get_bool(stored, "autopilot.global_pause")

    def tick_once(self) -> int:
        """扫描并推进一轮，返回实际尝试处理的链数。

        两道闸互不相同：``autopilot.enabled_global`` 只决定扫集后是否自动建链；
        ``autopilot.global_pause`` 是运行时 kill switch，开启后本轮直接不捞链、不发起
        任何新阶段，已在途的作业由各自执行器跑完。暂停、待人工与终态链本就不在
        ``list_runnable`` 的 SQL 状态集合内，全局恢复也不会绕过单链的人工等待。
        """
        if self._global_paused():
            return 0
        handled = 0
        for chain in chains.list_runnable(self._context.conn, self._limit):
            lock = self._lock_for(chain["id"])
            if not lock.acquire(blocking=False):
                continue  # 上一轮 tick 仍在处理该链，跳过重叠调度。
            handled += 1
            before_status = chain.get("status")
            try:
                self._process(chain)
            except Exception:  # noqa: BLE001 - 单链异常不能杀死守护线程或阻断其他剧
                logger.exception("自动链对账失败 chain_id=%s", chain.get("id"))
            finally:
                self._notify_settled(chain["id"], before_status)
                lock.release()
        return handled

    def _notify_settled(self, chain_id: str, before_status: Any) -> None:
        """自动推进把链送入待人工/致命/完成时发一次实时事件。

        以库里推进后的状态为准（执行器在同一调用内可能连跨分析→规划多步）；
        通知是增强副作用，读库或发送失败都不得影响调度与锁释放。这些终态/挂起
        状态不再被 list_runnable 捞起，因此正常情况下每条链只在转换当拍发一次。
        """
        if before_status not in chains.RUNNABLE_STATUSES:
            return
        try:
            after = chains.get(self._context.conn, chain_id)
        except Exception:  # noqa: BLE001 - 通知前读库失败仅跳过本拍事件
            logger.debug("自动链通知前重读失败 chain_id=%s", chain_id, exc_info=True)
            return
        if after is None or after.get("status") not in _NOTIFY_STATUSES:
            return
        emit = getattr(getattr(self._context, "notifier", None),
                       "production_chain_changed", None)
        if not callable(emit):
            return
        try:
            emit(after)
        except Exception:  # noqa: BLE001 - 通知通道异常不影响已落库的链状态
            logger.debug("自动链状态通知发送失败 chain_id=%s", chain_id, exc_info=True)

    def _run_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick_once()
            except Exception:  # noqa: BLE001 - 扫描级异常（如瞬时 DB 错误）下轮重试
                logger.exception("自动链对账轮询异常")
            self._wake.wait(self._interval)
            self._wake.clear()

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._wake.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="chain-reconciler", daemon=True
        )
        self._thread.start()

    def notify(self) -> None:
        """请求提前进入下一轮（作业终态 / 用户 resume 后的唤醒优化，非唯一推进机制）。"""
        self._wake.set()

    def stop(self, timeout: float = 5.0) -> None:
        self._stop.set()
        self._wake.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
        self._thread = None
