"""自动链生命周期状态机：动作能否迁移由这里裁决，仓储不做业务判断。

对账器与 RPC 在写 ``production_chains.status`` 前都应经过 :func:`ensure_transition`，
避免暂停后被旧一轮轮询写回 running、终态链又被延迟回调复活等竞争。
"""

from __future__ import annotations

from dramaclip.infra.storage.repos import production_chains as repo

#: 每个状态允许迁移到的目标；终态为空集。paused / waiting_human 都可在人工处理后继续。
_ALLOWED: dict[str, frozenset[str]] = {
    repo.STATUS_ENROLLED: frozenset({
        repo.STATUS_RUNNING,
        # 首次对账即遇缺 ASR / 0 可用集时，链不必先经过一次 running 才能叫人。
        repo.STATUS_WAITING_HUMAN,
        repo.STATUS_PAUSED,
        repo.STATUS_CANCELLED,
        repo.STATUS_FAILED_FATAL,
    }),
    repo.STATUS_RUNNING: frozenset({
        repo.STATUS_PAUSED,
        repo.STATUS_WAITING_HUMAN,
        repo.STATUS_DONE,
        repo.STATUS_FAILED_FATAL,
        repo.STATUS_CANCELLED,
    }),
    repo.STATUS_WAITING_HUMAN: frozenset({
        repo.STATUS_RUNNING,
        repo.STATUS_PAUSED,
        repo.STATUS_CANCELLED,
        repo.STATUS_FAILED_FATAL,
    }),
    repo.STATUS_PAUSED: frozenset({
        repo.STATUS_RUNNING,
        repo.STATUS_CANCELLED,
    }),
    repo.STATUS_DONE: frozenset(),
    repo.STATUS_FAILED_FATAL: frozenset(),
    repo.STATUS_CANCELLED: frozenset(),
}


class InvalidTransition(ValueError):
    """当前状态不允许迁移到目标状态。"""

    def __init__(self, current: str, target: str) -> None:
        super().__init__(f"自动链状态 {current} 不能迁移到 {target}")
        self.current = current
        self.target = target


def can_transition(current: str, target: str) -> bool:
    """同状态视为幂等放行；其余按白名单判断，未知当前状态一律不放行。"""
    if current == target:
        return True
    return target in _ALLOWED.get(current, frozenset())


def ensure_transition(current: str, target: str) -> None:
    """非法迁移抛 :class:`InvalidTransition`；合法或幂等时正常返回。"""
    if not can_transition(current, target):
        raise InvalidTransition(current, target)
