"""算力回执：请求归一、报告不变量、显式承诺的统一异常。

引擎不各拼一套 JSON：`auto` 才允许试 GPU 后回退，显式 `gpu`/`cuda` 是承诺。
`actual` 允许视频编码器名（nvenc/amf/qsv/libx264），不局限在设备；视频编码
的段级回退是既有的可用性保护，允许发生但必须带原因、落在 libx264 且可见。

请求词汇（2026-11-19 业主裁决）：**auto / gpu / cpu**——cuda/xpu/dml 都是 GPU
加速的厂商后端，用户词汇不区分厂商；`actual/resolved` 恒记厂商真值做诊断。
- `gpu` = 承诺走本机最优 GPU 线路（cuda > vulkan > xpu > dml，过能力表过滤），落 CPU
  即违约；
- `cuda` 降级为遗留别名（归一时映射 gpu）：设置表旧值兼容，N 卡机上语义不变；
- `xpu`/`dml` 是后端钉子（门禁脚本/worker 探针用），承诺语义与具体后端绑定：
  请求 xpu 落 dml 照样判违约。
Intel XPU 通道（torch xpu 轮，2026-10-25）：`resolved/actual` 允许 `"xpu"`。
分离的 DirectML 通道：`resolved/actual` 允许 `"dml"`。
跨厂商 Vulkan 通道（llama.cpp 视觉轨）：`resolved/actual` 允许 `"vulkan"`。
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

_REQUESTED = frozenset({"auto", "gpu", "cpu", "cuda", "xpu", "dml"})
#: gpu 承诺可兑现的线路（actual 值）；CPU 永远不在内。
_GPU_LINES = frozenset({"cuda", "vulkan", "sycl", "rocm", "metal", "xpu", "dml"})


class ComputeUnavailableError(RuntimeError):
    """请求的算力不可用（显式承诺失败、或成功路径的实际设备违约）。"""


def device_kind(value: str) -> str:
    """worker/模型落点字符串 → 三档真值（cuda/xpu/cpu）。

    P2-11 单源：各引擎的 hello/model 收点此前各自 startswith("cuda") 二分，
    xpu 落点被谎报成 cpu（indextts2 的 Arc 130T 实锤同款）。设备真值只此一处。
    """
    text = (value or "").strip().lower()
    if text.startswith("cuda"):
        return "cuda"
    if text.startswith("xpu"):
        return "xpu"
    return "cpu"


def normalize_requested(value: str | None) -> str:
    requested = (value or "auto").strip().lower()
    if requested == "cuda":
        # 遗留别名：设置表存量值/旧门禁名。归一到 gpu，实际线路由解析层给真值。
        requested = "gpu"
    if requested not in _REQUESTED:
        raise ValueError(f"未知算力请求: {value!r}（可用: auto / gpu / cpu）")
    return requested


@dataclass(frozen=True)
class ComputeReport:
    component: str
    requested: str = "auto"
    resolved: str = "cpu"
    actual: str = "unknown"
    fallback: bool = False
    reason: str = ""
    device: str = ""

    def __post_init__(self) -> None:
        if not self.component or not self.resolved or not self.actual:
            raise ValueError("compute 回执的 component/resolved/actual 不能为空")
        if self.requested not in _REQUESTED:
            raise ValueError(f"未知算力请求: {self.requested!r}")
        if self.fallback and not self.reason.strip():
            raise ValueError("fallback=true 必须带原因")
        if self.fallback and self.component == "video.encode":
            # 视频回退的单位是编码器而不是设备：硬编段失败后整片重跑 libx264。
            # 显式硬编也可能走到这里（段级可用性保护不取消），但必须可见。
            if (
                self.requested not in {"auto", "gpu", "cuda"}
                or self.actual != "libx264"
                or self.resolved == self.actual
            ):
                raise ValueError("video.encode 的 fallback 只表示硬编失败后整片重跑 libx264")
        elif self.fallback and (
            self.requested != "auto"
            or self.resolved not in _GPU_LINES
            or self.actual != "cpu"
        ):
            raise ValueError("fallback=true 只表示 auto 下试过 GPU 后落 CPU，且必须带原因")
        if self.requested == "cpu" and self.resolved in _GPU_LINES:
            raise ValueError("requested=cpu 不得解析到 GPU 后端")
        if not self.device:
            object.__setattr__(self, "device", self.actual)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def remember(report: ComputeReport) -> dict[str, Any]:
    return report.to_dict()


def assert_success(report: ComputeReport) -> None:
    """成功路径的最后一道防假绿：unknown / 显式承诺落空都判违约。"""
    if report.actual == "unknown":
        raise ComputeUnavailableError(
            f"{report.component} 成功路径没有实际设备证据（actual=unknown）"
        )
    if report.component == "video.encode":
        if report.requested == "cpu" and report.actual != "libx264":
            raise ComputeUnavailableError(
                f"{report.component} 请求 cpu，实际 {report.actual}"
            )
        if report.actual != report.resolved and not report.fallback:
            raise ComputeUnavailableError(
                f"{report.component} 实际编码器 {report.actual} 与解析 {report.resolved} 不一致，"
                "且没有回退记录"
            )
        return
    if report.actual == "cloud":
        return  # 云端忽略本地设备请求，不算回退也不受承诺约束
    if report.requested == "gpu" and report.actual not in _GPU_LINES:
        raise ComputeUnavailableError(
            f"{report.component} 请求 gpu，实际 {report.actual}：{report.reason or '无原因'}"
        )
    if report.requested in ("cuda", "xpu", "dml") and report.actual != report.requested:
        # 后端钉子：请求具体后端就兑现具体后端（门禁钉线路用）
        raise ComputeUnavailableError(
            f"{report.component} 请求 {report.requested}，实际 {report.actual}："
            f"{report.reason or '无原因'}"
        )
    if report.requested == "cpu" and report.actual not in {"cpu", "cloud"}:
        raise ComputeUnavailableError(
            f"{report.component} 请求 cpu，实际 {report.actual}"
        )


def cloud(component: str, requested: str = "auto") -> ComputeReport:
    return ComputeReport(
        component=component, requested=normalize_requested(requested),
        resolved="cloud", actual="cloud",
    )


def unsupported(component: str, requested: str, reason: str) -> ComputeReport:
    return ComputeReport(
        component=component, requested=normalize_requested(requested),
        resolved="cpu", actual="cpu", reason=reason,
    )
