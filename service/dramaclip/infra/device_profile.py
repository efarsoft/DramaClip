"""设备分档与引擎能力结论：探测快照 → 档位 / 各引擎可用性 / 驱动引导。

纯函数，供 system.health 现算（便宜且无 IO）。分档判据只看硬件事实
（显存、驱动支持的 CUDA 上限），「运行时装没装」是另一层状态，由
cuda_runtime.status 提供，profile 里合成为 ready 结论。

档位阈值按本项目各负载的实测显存需求定：whisper large-v3（fp16 ~5GB）、
IndexTTS-2.5（registry notes 4GB+）、本地视觉轨三档（2B/4B/8B 权重
fp16 估算 6/8/16GB，首跑以 verify 为准）。
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import Any

from dramaclip.infra import gpu

# cuda_runtime 钉 cu12：CUDA 12.x 官方矩阵的 Windows 最低驱动（551.61，取整 551）
_MIN_DRIVER_MAJOR = 551
_DRIVER_URL = "https://www.nvidia.cn/drivers/lookup/"

_TIER_LABELS = {
    "none": "未检测到独立显卡",
    "low": "入门（<6GB 显存）",
    "entry": "标准（6-11GB 显存）",
    "mid": "主力（12-19GB 显存）",
    "high": "高配（20GB+ 显存）",
}
# 非 NVIDIA 主机有卡是事实：视频硬编之外，0.3 起本地语音/视觉都有 Vulkan 线路。
_VENDOR_TIER_LABELS = {
    "amd": "AMD 显卡 · 视频硬编，本地语音/视觉可走 Vulkan",
    "intel": "Intel 显卡 · 视频硬编，本地语音/视觉可走 Vulkan",
    "other": "其他显卡 · 本地语音/视觉可走 Vulkan",
}
_INTEL_ARC_TIER_LABEL = "Intel Arc 显卡 · 视频硬编，本地语音/视觉可走 Vulkan"
_VENDOR_RECOMMENDATIONS = {
    "amd": "视频导出可用本卡硬件编码（AMF，导出时真试编）；"
    "本地语音/视觉可装 audio.cpp / llama.cpp 的 Vulkan 档，也可改用云端引擎；"
    "旧版 torch 引擎仍走 CPU",
    "intel": "视频导出可用本卡硬件编码（QSV，导出时真试编）；"
    "本地语音/视觉可装 audio.cpp / llama.cpp 的 Vulkan 档"
    "（Intel Arc 建议开启 ReBAR），也可改用云端引擎；旧版 torch 引擎需 Intel XPU 轮",
    "other": "视频导出会在真试编后选择硬编或 libx264；"
    "本地视觉可装 Vulkan 档，其他本地引擎当前走 CPU，可改用云端引擎",
}
_PENDING_LABEL = "显卡探测中…"
_PENDING_RECOMMENDATION = "显卡状态探测中：本地引擎均可先用 CPU 运行"
_NO_CARD_RECOMMENDATION = "推荐启用云端引擎（百炼）：本地 GPU 加速不可用或显存不足"
_VRAM_UNKNOWN_LABEL = "NVIDIA 显卡 · 显存信息不可读"

#: 能力键的唯一清单：设备解析入口与前端都按这张表取数，别处不再抄一份。
CAPS = (
    "faster_whisper_gpu",
    "funasr_gpu",
    "indextts2_gpu",
    "vocal_separation_gpu",
    "local_visual_2b",
    "local_visual_4b",
    "local_visual_8b",
)
_PROBING_HINTS = {
    "faster_whisper_gpu": "显卡状态探测中：转写暂走 CPU",
    "funasr_gpu": "显卡状态探测中：转写暂走 CPU",
    "indextts2_gpu": "显卡状态探测中：音色克隆暂走 CPU",
    "vocal_separation_gpu": "显卡状态探测中：人声分离暂走 CPU",
    "local_visual": "显卡状态探测中",
}
_NON_NVIDIA_HINTS = {
    "faster_whisper_gpu": "转写 GPU 加速需要 NVIDIA CUDA，当前走 CPU",
    "funasr_gpu": "转写 GPU 加速需要 NVIDIA CUDA，当前走 CPU",
    "indextts2_gpu": "音色克隆 GPU 加速需要 NVIDIA CUDA，当前走 CPU",
    "vocal_separation_gpu": "人声分离 GPU 加速仅支持 NVIDIA CUDA，当前走 CPU",
    "local_visual": "本地视觉模型需要 GPU 运行时（N 卡 CUDA / AMD·Intel Vulkan），当前不可用",
}
_REASON_PROBING = "显卡状态探测中"
_REASON_NON_NVIDIA = "本机无 NVIDIA 显卡，加速需要 CUDA"
_REASON_DRIVER_UNKNOWN = "未检测到 NVIDIA 驱动"
_REASON_ceiling_unknown = "驱动已识别但 CUDA 上限读不出"
_REASON_DRIVER_OLD = "驱动支持的 CUDA 上限低于 12"
_REASON_VRAM_UNKNOWN = "显存信息不可读"
_REASON_VRAM_LOW = "显存不足 4GB"
_REASON_RUNTIME_MISSING = "CUDA 运行库未安装"
_REASON_TORCH_CPU_WHEEL = "本地运行环境的 torch 是 CPU 轮"
# torch cu128（tts-venv）的可执行内核下界：低于此算力装得上、算子无内核（2026-10-16 实测）
_TORCH_MIN_CC = (7, 0)


def tier_of(vendor: str, memory_total_mb: int) -> str:
    """显存分档：只有 NVIDIA 且显存真读得到才分档，其余一律 none。

    「显存读不到」不是小卡：非 N 卡不采信 AdapterRAM（UInt32 普遍失真），N 卡掉了
    nvidia-smi 也是 0——都归 none，由厂商标签与驱动分支各自说清原因。
    """
    if vendor != "nvidia" or memory_total_mb <= 0:
        return "none"
    gb = memory_total_mb / 1024.0
    if gb < 6.0:
        return "low"
    if gb < 12.0:
        return "entry"
    if gb < 20.0:
        return "mid"
    return "high"


def _cuda_major_ok(max_cuda_version: str) -> bool:
    """驱动支持的 CUDA 上限 ≥ 12（cuda_runtime 钉 cu12 的硬门槛）。"""
    digits = "".join(ch if ch.isdigit() else " " for ch in max_cuda_version).split()
    return bool(digits) and int(digits[0]) >= 12


def _driver_version_at_least(driver_version: str, major: int) -> bool:
    digits = "".join(ch if ch.isdigit() else " " for ch in driver_version).split()
    return bool(digits) and int(digits[0]) >= major


def _torch_variant_is_cuda() -> bool:
    """tts-venv 变体标记 == cuda（打包态 funasr worker 环境的零探针判据）。"""
    from dramaclip.infra.model_manager import tts_runtime
    from dramaclip.infra.paths import resolve_data_dir

    return tts_runtime.torch_variant(resolve_data_dir()) == "cuda"


# dev 态服务进程自带 torch（service/.venv GPU 轮）——funasr 在主进程内跑，
# ready 判据必须看它的**执行级实况**：is_available 只是设备级检测，sm_52 这类
# 无内核的卡它照样 True，第一次真算就崩（真机 2026-10-20 实锤：M4000 cu126
# is_available=True 但 kernel 全不可执行——「已在 GPU」一度是假话）。
# 进程内缓存：torch 导入秒级，只付一次。
_SERVICE_TORCH_STATE: tuple[bool, bool, str] | None = None


def _service_torch_state() -> tuple[bool, bool, str]:
    """（torch_cuda 可真算, torch 在场, 算力标签）。探针一次定案，进程内缓存。"""
    global _SERVICE_TORCH_STATE
    if _SERVICE_TORCH_STATE is None:
        try:
            import torch

            if not torch.cuda.is_available():
                _SERVICE_TORCH_STATE = (False, True, "")
            else:
                cc = ".".join(map(str, torch.cuda.get_device_capability(0)))
                try:
                    x = torch.randn(8, 8, device="cuda")
                    _ = bool((x @ x.T).sum())
                    _SERVICE_TORCH_STATE = (True, True, cc)
                except Exception:  # noqa: BLE001 - 无内核卡：检测过、执行必崩
                    _SERVICE_TORCH_STATE = (False, True, cc)
        except Exception:  # noqa: BLE001 - 打包态主进程零 torch：判据回落 tts-venv 标记
            _SERVICE_TORCH_STATE = (False, False, "")
    return _SERVICE_TORCH_STATE


def _service_torch_is_cuda() -> bool:
    return _service_torch_state()[0]


_SERVICE_TORCH_XPU: bool | None = None


def service_torch_has_xpu() -> bool:
    """dev 态主进程 torch 是否带可真算的 XPU 后端（进程内缓存，与 cuda 探针同款）。

    False 的两种来路要分开看：主进程有 torch 但构建无 XPU（dev 态 PyPI 轮）——
    funasr 进程内路径的 xpu 线是死的；主进程零 torch（打包态）——False 只说明
    探不了，判据回落 tts-venv 变体标记（``service_torch_present()`` 分辨来路）。
    """
    global _SERVICE_TORCH_XPU
    if _SERVICE_TORCH_XPU is None:
        try:
            import torch

            if not torch.xpu.is_available():
                _SERVICE_TORCH_XPU = False
            else:
                x = torch.randn(8, 8, device="xpu")
                _SERVICE_TORCH_XPU = bool((x @ x.T).sum())
        except Exception:  # noqa: BLE001 - 零 torch/坏装都算探不了
            _SERVICE_TORCH_XPU = False
    return _SERVICE_TORCH_XPU


def service_torch_present() -> bool:
    """主进程 torch 在场（dev 态）——在场时 funasr 走进程内，缺席走 tts-venv worker。"""
    return _service_torch_state()[1]


# ctranslate2 的 GPU 内核下界：低于此算力（如 Maxwell sm_52）没有可执行 kernel，
# whisper GPU 加速永久不可用——上游硬边界，与驱动/运行库无关（10 月中定论）。
_CTRANSLATE2_MIN_CC = (6, 1)


def _parse_cc(raw: str) -> tuple[int, int] | None:
    try:
        major, minor = raw.split(".")
        return (int(major), int(minor))
    except (ValueError, AttributeError):
        return None


def _cap(ok: bool, ready: bool, hint: str, reason: str) -> dict[str, Any]:
    """能力项的形状唯一出口：reason 是给程序与界面标签用的短句，hint 是给人看的整句。"""
    return {"ok": ok, "ready": ready, "hint": hint, "reason": reason}


def _tts_torch_variant(override: str | None) -> str:
    """tts-venv 的 torch 变体：调用方给了就用调用方的（按它自己的 data_dir），否则现读全局。"""
    if override is not None:
        return override if override in ("cuda", "cpu", "xpu") else "unknown"
    from dramaclip.infra.model_manager import tts_runtime as _ttr
    from dramaclip.infra.paths import resolve_data_dir as _rdd

    value = _ttr.torch_variant(_rdd())
    return value if value in ("cuda", "cpu", "xpu") else "unknown"


def _snapshot_intel_xpu_adapter(snapshot: dict[str, Any]) -> bool:
    """快照里是否存在 Arc/Ultra 级 Intel 适配器（XPU 轮的可运行判据）。"""
    adapters = snapshot.get("adapters") or []
    return any(
        isinstance(adapter, dict) and gpu.is_intel_arc(adapter) for adapter in adapters
    )


def _snapshot_intel_arc(snapshot: dict[str, Any], vendor: str, name: str) -> bool:
    """主机是否有 Intel Arc 显卡（含多卡快照里的 Arc 副卡）。"""
    if vendor != "intel":
        return False
    if _snapshot_intel_xpu_adapter(snapshot):
        return True
    return gpu.is_intel_arc({"vendor": vendor, "name": name})


def _driver_facts(
    snapshot: dict[str, Any], nvidia_hw: bool
) -> tuple[bool, bool, bool, dict[str, Any], str]:
    """驱动在家/驱动太旧/CUDA 上限读不出，三件事分开答，别互相冒充。

    WMI 的 DriverVersion 能答「驱动在不在」（显卡名与版本并排出现时就说明驱动在），
    nvidia-smi 只负责显存与 CUDA 上限。把「smi 挂了」写成「驱动信息不可读」，界面上就
    会同时出现「Quadro M4000·8GB」和「NVIDIA 驱动信息不可读」——两块字互相打脸。
    """
    driver_version = str(snapshot.get("driver_version") or "")
    max_cuda_version = str(snapshot.get("max_cuda_version") or "")
    # 字段缺失（旧快照/部分探测）不等于版本为空：只有「枚举到了但读出版本空」才算没驱动
    driver_missing = nvidia_hw and "driver_version" in snapshot and driver_version == ""
    ceiling_unknown = nvidia_hw and max_cuda_version == "" and driver_version != ""
    driver_old = nvidia_hw and max_cuda_version != "" and not _cuda_major_ok(max_cuda_version)
    reason = ""
    if driver_missing:
        reason = "未检测到 NVIDIA 驱动（系统驱动枚举里读不到版本号）：请安装 NVIDIA 驱动后重试"
    elif ceiling_unknown:
        reason = (
            f"驱动 {driver_version} 已识别，但读不出它支持的 CUDA 上限（nvidia-smi 不可用）："
            "显存与 CUDA 版本均未知，换驱动不解决这一问题"
        )
    elif driver_old:
        reason = (
            f"驱动支持的 CUDA 上限 {max_cuda_version} 低于 12，GPU 加速（CUDA 运行库）无法启用"
        )
    guidance = {
        # 驱动在场时不给「装驱动」的按钮：把用户支去装一个已经装好的东西，比不说话更坏
        "needed": driver_missing or driver_old,
        "url": _DRIVER_URL,
        "min_driver": str(_MIN_DRIVER_MAJOR),
        "reason": reason,
    }
    return driver_missing, ceiling_unknown, driver_old, guidance, driver_version


def _recommendation(
    *,
    probing: bool,
    nvidia_hw: bool,
    is_nvidia: bool,
    driver_version: str,
    driver_missing: bool,
    driver_old: bool,
    ceiling_unknown: bool,
    cc_raw: str,
    torch_blocked: bool,
    max_cuda_version: str,
    vendor: str,
    tier: str,
    runtime_tail: str,
) -> str:
    """顶行那句人话：先说最拦路的那一件，且不许把「卡太老」说成「驱动坏了」。"""
    if probing:
        return _PENDING_RECOMMENDATION
    if driver_missing:
        return "未检测到 NVIDIA 驱动：装上驱动后重试，或改用云端引擎"
    if nvidia_hw and not is_nvidia:
        seen = f"（驱动 {driver_version} 已识别，只是显存读不到）" if driver_version else ""
        return (
            f"NVIDIA 显卡在场但显存信息不可读{seen}：显存未知，"
            "可继续用 CPU 或云端引擎，重装驱动通常也不改变这一读数"
        )
    if torch_blocked and cc_raw:
        # 卡太老优先于驱动太旧：算力不够时换驱动也点不亮，说成驱动问题等于让用户白折腾
        return (
            f"此卡算力 sm_{cc_raw} 低于 torch 需要的 sm_70：CUDA 加速用不上（与驱动无关），"
            "本地配音请走 CPU 或云端引擎"
        )
    if driver_old:
        return (
            f"驱动支持的 CUDA 上限 {max_cuda_version} 低于 12："
            "先更新 NVIDIA 驱动，或改用云端引擎"
        )
    if ceiling_unknown:
        return (
            f"驱动 {driver_version} 已识别，但读不出它支持的 CUDA 上限："
            "GPU 加速无法确认，可先用 CPU 或云端引擎"
        )
    if vendor in _VENDOR_RECOMMENDATIONS:
        return _VENDOR_RECOMMENDATIONS[vendor]
    if tier in ("none", "low"):
        return _NO_CARD_RECOMMENDATION
    return "本地 GPU 引擎可启用" + runtime_tail


def _visual_caps(
    *,
    probing: bool,
    nvidia_hw: bool,
    is_nvidia: bool,
    vram_gb: float,
    vendor: str,
    visual_backend: str,
    hardware_ok: bool,
    hw_hint: str,
    hw_reason: str,
    note: Callable[[str, bool], tuple[str, str, bool]],
) -> dict[str, dict[str, Any]]:
    """本地视觉轨三档（llama.cpp llama-server，非 torch 体系）。

    N 卡走 CUDA 档、其他显卡走 Vulkan 档，两档资产各自带运行库。这里是静态
    结论，实际后端以会话首次拉起时的设备清单与任务回执为准；N 卡显存下限为
    fp16 权重的保守估算（4B Q4 实测占用 5.2GB）。
    """
    visual: dict[str, dict[str, Any]] = {}
    for v_key, floor_gb in (
        ("local_visual_2b", 6.0),
        ("local_visual_4b", 8.0),
        ("local_visual_8b", 16.0),
    ):
        v_hint, v_reason, _short = note(v_key, True)
        v_ready = False
        if probing:
            v_ok = False
        elif nvidia_hw:
            v_ok = is_nvidia and vram_gb >= floor_gb
            if not is_nvidia:
                v_hint, v_reason = hw_hint, hw_reason
            elif not v_ok:
                v_hint = f"本地视觉模型需 {floor_gb:.0f}GB+ 显存（当前 {vram_gb:.1f}GB）"
                v_reason = f"显存不足 {floor_gb:.0f}GB"
            elif visual_backend == "cuda":
                v_ready = hardware_ok
                if not v_ready:
                    v_hint, v_reason = hw_hint, hw_reason
            elif visual_backend == "vulkan":
                # Vulkan 档在 N 卡上可用（慢约一倍）：装错档不该判「不可用」
                v_ready = True
                v_reason = "视觉运行时为 Vulkan 档"
            elif visual_backend:
                v_hint = f"视觉运行时是 {visual_backend} 档：N 卡应装 CUDA 档"
                v_reason = "视觉运行时后端不匹配"
            else:
                v_hint = "安装视觉运行时（N 卡 CUDA 档约 0.6~0.7GB）后画面理解可走本卡"
                v_reason = "视觉运行时未安装"
        else:
            # 非 N 卡：Vulkan 是唯一本地线路；显存读不到，按运行时实测把关
            v_ok = vendor in ("amd", "intel", "other")
            if not v_ok:
                v_hint = (
                    "本地视觉模型需要 GPU 运行时（N 卡 CUDA / AMD·Intel Vulkan），"
                    "本机无可用显卡"
                )
                v_reason = "未检测到可用显卡"
            elif visual_backend == "vulkan":
                v_ready = True
                v_reason = "视觉运行时为 Vulkan 档"
            elif visual_backend:
                v_hint = f"视觉运行时是 {visual_backend} 档：A 卡/I 卡请卸载重装换 Vulkan 档"
                v_reason = "视觉运行时后端不匹配"
            else:
                v_hint = "安装视觉运行时（Vulkan 档约 37MB）后画面理解可走本卡"
                v_reason = "视觉运行时未安装"
        visual[v_key] = _cap(v_ok, v_ready, v_hint, v_reason)
    return visual


def profile(
    snapshot: dict[str, Any],
    cuda_runtime_installed: bool,
    *,
    separation_ort: dict[str, Any] | None = None,
    torch_variant: str | None = None,
    visual_backend: str = "",
) -> dict[str, Any]:
    """探测快照 + 运行库/ORT/torch 安装态 → 设备档位与各引擎能力结论。

    ``separation_ort`` 是 tts_runtime.ort_state（安装期真实 session 探测的 marker）；
    ``torch_variant`` 是 tts_runtime.torch_variant；``visual_backend`` 是
    llama_device.build_backend（视觉轨 llama-server 旁带的是 cuda / vulkan / 空）。
    三者由调用方按**自己的 data_dir** 读进来：本函数不许再去猜全局 data_dir，否则
    system.health 与解析入口会各得结论。
    安装态与可用态分开——GPU 轮装上了但 session 落 CPU 时必须如实不 ready。
    """
    vendor = str(snapshot.get("vendor") or "none")
    name = str(snapshot.get("name") or "")
    memory_total_mb = int(snapshot.get("memory_total_mb") or 0)
    max_cuda_version = str(snapshot.get("max_cuda_version") or "")
    probing = vendor == "unknown"
    nvidia_hw = vendor == "nvidia"
    tier = tier_of(vendor, memory_total_mb)
    is_nvidia = nvidia_hw and tier != "none"  # N 卡且显存可读
    vram_gb = memory_total_mb / 1024.0

    # ctranslate2 对这张卡是否可用：快照里的 compute_cap（nvidia-smi 采）与内核下界比；
    # 快照缺该字段时回落 torch 执行级探针的算力标签
    cc_raw = str(snapshot.get("compute_cap") or "") or _service_torch_state()[2]
    cc = _parse_cc(cc_raw)
    whisper_blocked = cc is not None and cc < _CTRANSLATE2_MIN_CC
    torch_blocked = cc is not None and cc < _TORCH_MIN_CC

    # §3.3 三分支：读不到（unknown）与读到了但太低（old）是两件事，前者不能冒充后者。
    driver_missing, ceiling_unknown, driver_old, driver_guidance, driver_version = _driver_facts(
        snapshot, nvidia_hw
    )

    cuda_ok = is_nvidia and _cuda_major_ok(max_cuda_version)
    variant = _tts_torch_variant(torch_variant)
    # Intel XPU 双门：主机有 Arc/Ultra 级适配器 且 tts-venv 装的是 xpu 轮——
    # 两条都真才点亮 torch 系引擎（funasr/indextts/cosyvoice/kokoro）的 XPU 结论
    intel_xpu = (
        vendor == "intel"
        and variant == "xpu"
        and _snapshot_intel_xpu_adapter(snapshot)
    )

    if probing:
        tier_label = _PENDING_LABEL
    elif nvidia_hw:
        tier_label = _TIER_LABELS[tier] if tier != "none" else _VRAM_UNKNOWN_LABEL
    elif intel_xpu:
        tier_label = "Intel 显卡 · XPU 加速（算子覆盖未经验证）"
    elif _snapshot_intel_arc(snapshot, vendor, name):
        tier_label = _INTEL_ARC_TIER_LABEL
    else:
        tier_label = _VENDOR_TIER_LABELS.get(vendor) or _TIER_LABELS["none"]

    runtime_tail = "（安装 CUDA 运行库后生效）" if is_nvidia and not cuda_runtime_installed else ""
    recommendation = _recommendation(
        probing=probing,
        nvidia_hw=nvidia_hw,
        is_nvidia=is_nvidia,
        driver_version=driver_version,
        driver_missing=driver_missing,
        driver_old=driver_old,
        ceiling_unknown=ceiling_unknown,
        cc_raw=cc_raw,
        torch_blocked=torch_blocked,
        max_cuda_version=max_cuda_version,
        vendor=vendor,
        tier=tier,
        runtime_tail=runtime_tail,
    )
    if intel_xpu and not probing:
        recommendation = (
            "ASR/音色克隆可走 Intel XPU（算子覆盖未经验证，失败自动回退 CPU 或改用云端引擎）；"
            "视频导出可用本卡硬件编码（QSV，导出时真试编）"
        )

    def note(cap_key: str, local: bool = False) -> tuple[str, str, bool]:
        """待定/非 NVIDIA 两类短路：(hint, reason, 是否短路)。"""
        short = cap_key if not local else "local_visual"
        if probing:
            return _PROBING_HINTS[short], _REASON_PROBING, True
        if not nvidia_hw:
            return _NON_NVIDIA_HINTS[short], _REASON_NON_NVIDIA, True
        return "", "", False

    def hardware_block() -> tuple[str, str]:
        """NVIDIA 主机的硬件门禁：显存/驱动过关则空，否则给 (hint, reason)。"""
        if driver_missing:
            return "未检测到 NVIDIA 驱动，无法确认 CUDA 12 支持", _REASON_DRIVER_UNKNOWN
        if not is_nvidia:
            return "需 4GB+ 显存且驱动支持 CUDA 12+（显存信息不可读）", _REASON_VRAM_UNKNOWN
        if vram_gb < 4.0:
            return "需 4GB+ 显存且驱动支持 CUDA 12+（显存不足 4GB）", _REASON_VRAM_LOW
        if ceiling_unknown:
            return (
                f"驱动 {driver_version} 已识别，但读不出 CUDA 上限，无法确认 CUDA 12",
                _REASON_ceiling_unknown,
            )
        if not cuda_ok:
            return "需 4GB+ 显存且驱动支持 CUDA 12+", _REASON_DRIVER_OLD
        return "", ""

    hw_hint, hw_reason = hardware_block()
    hardware_ok = hw_hint == ""

    # 分支顺序即 §3.4 的口径：待定/非 NVIDIA 的厂商文案 → NVIDIA 硬件门禁（含驱动不可读）
    # → 该条栈自己的运行时/算力判据。写反了就会给 AMD 主机报「CUDA 运行库未安装」。
    fw_hint, fw_reason, fw_short = note("faster_whisper_gpu")
    # faster-whisper（ctranslate2 CUDA + cuda_runtime DLL，已实装）：算力低于内核下界
    # （如 Maxwell sm_52）时如实标「不支持」，不给一颗运行库装上也点不亮的绿灯
    whisper_ok = hardware_ok and not whisper_blocked
    whisper_ready = whisper_ok and cuda_runtime_installed
    if not fw_short:
        if not hardware_ok:
            fw_hint, fw_reason = hw_hint, hw_reason
        elif whisper_blocked:
            fw_hint = (
                f"此卡算力 sm_{cc_raw} 无 ctranslate2 计算内核，whisper GPU 加速不可用；"
                "转写请用 funasr（N 卡上已在 GPU）或 CPU"
            )
            fw_reason = f"算力 sm_{cc_raw} 低于 ctranslate2 下界 sm_61"
        elif not cuda_runtime_installed:
            fw_hint, fw_reason = "CUDA 运行库未安装（安装后转写可走 GPU）", _REASON_RUNTIME_MISSING
        else:
            fw_hint, fw_reason = "", ""

    tts_hint, tts_reason, tts_short = note("indextts2_gpu")
    # IndexTTS-2.5 音色克隆（registry notes：4GB+ 显存）走 tts-venv 的 torch cu128：
    # ready 由该变体决定——「装上了」不等于「在 GPU 上算」
    indextts_ok = hardware_ok and not torch_blocked
    indextts_ready = indextts_ok and variant == "cuda"
    if not tts_short:
        if not hardware_ok:
            tts_hint, tts_reason = hw_hint, hw_reason
        elif torch_blocked:
            tts_hint = f"此卡算力 sm_{cc_raw} 低于 torch cu128 下界 sm_70，音色克隆走 CPU"
            tts_reason = f"算力 sm_{cc_raw} 低于 torch cu128 下界 sm_70"
        elif variant != "cuda":
            tts_hint = "本地运行环境的 torch 是 CPU 轮：到配音页点「修复运行环境」可换装 GPU 轮"
            tts_reason = _REASON_TORCH_CPU_WHEEL
        else:
            tts_hint, tts_reason = "", ""

    fa_hint, fa_reason, fa_short = note("funasr_gpu")
    # funasr 不写静态下限：它可能跑在打包态的 tts-venv（cu128）或 dev 态主进程 torch
    # （构建不同，sm_52 也能实跑在 GPU）——两种实况分别探测，静态线会造假阴性。
    funasr_ok = hardware_ok
    funasr_ready = funasr_ok and (_service_torch_is_cuda() or variant == "cuda")
    if not fa_short:
        if not hardware_ok:
            fa_hint, fa_reason = hw_hint, hw_reason
        elif not funasr_ready:
            fa_hint = "到 ASR 页点「修复运行环境」装上 CUDA 轮后生效（N 卡自动选轮）"
            fa_reason = _REASON_TORCH_CPU_WHEEL
        else:
            fa_hint, fa_reason = "", ""

    # 人声分离走 audio-separator/onnxruntime：GPU 需要 CUDA EP + cuda_runtime 的
    # cublas/cudnn/cudart/cufft。ready 以安装期真实 session 探测的 marker 为准；
    # 实际任务仍由 worker 回执二次确认。
    sep_hint, sep_reason, sep_short = note("vocal_separation_gpu")
    ort_gpu = bool(separation_ort is not None and separation_ort.get("gpu"))
    separation_ready = hardware_ok and cuda_runtime_installed and ort_gpu
    if not sep_short:
        if not hardware_ok:
            sep_hint, sep_reason = hw_hint, hw_reason
        elif not cuda_runtime_installed:
            sep_hint = "CUDA 运行库未安装（安装后可重跑本地运行环境以启用 GPU 分离）"
            sep_reason = _REASON_RUNTIME_MISSING
        elif separation_ort is None or separation_ort.get("variant") in (None, "unknown"):
            sep_hint = "ONNX Runtime 运行后端未探测：重跑本地运行环境以启用 GPU 分离"
            sep_reason = "ONNX Runtime 后端未探测"
        elif not ort_gpu:
            sep_hint = str(
                (separation_ort or {}).get("reason") or "ONNX Runtime 为 CPU 版，分离走 CPU"
            )
            sep_reason = "ONNX Runtime 为 CPU 后端"
        else:
            sep_hint, sep_reason = "", ""

    visual = _visual_caps(
        probing=probing,
        nvidia_hw=nvidia_hw,
        is_nvidia=is_nvidia,
        vram_gb=vram_gb,
        vendor=vendor,
        visual_backend=visual_backend,
        hardware_ok=hardware_ok,
        hw_hint=hw_hint,
        hw_reason=hw_reason,
        note=note,
    )

    caps = {
        "faster_whisper_gpu": _cap(whisper_ok, whisper_ready, fw_hint, fw_reason),
        "indextts2_gpu": _cap(indextts_ok, indextts_ready, tts_hint, tts_reason),
        "funasr_gpu": _cap(funasr_ok, funasr_ready, fa_hint, fa_reason),
        # 分离的 ok 就是硬件门禁：它没有静态算力下界（ORT 在 sm_52 实测可用，官方下限未核对）
        "vocal_separation_gpu": _cap(hardware_ok, separation_ready, sep_hint, sep_reason),
        **visual,
    }
    if intel_xpu:
        # 覆盖 note() 的非 NVIDIA 短路：Intel XPU 主机上 torch 系两引擎点亮 XPU；
        # faster_whisper（ctranslate2 无 XPU 后端）维持现状。分离不再「另批」：
        # worker auto 本就按 CUDA>DML>CPU 选路（separation_worker._provider_plan），
        # ORT DML 装好即点亮——此前徽标漏报 DML 实况（2026-11-19 Arc 130T 实测
        # --probe-dml 真算 PASS，徽标却写「仅支持 NVIDIA CUDA」）。
        # 双实况门（2026-11-19 自检实锤）：funasr dev 态跑主进程 torch（PyPI 轮
        # 无 XPU），indextts2/cosyvoice 恒走 tts-venv worker（xpu 轮）——主进程
        # torch 在场且探不出 XPU 时只熄 funasr 灯，TTS 灯与 torch_device 不动。
        funasr_xpu_dead = service_torch_present() and not service_torch_has_xpu()
        if funasr_xpu_dead:
            caps["funasr_gpu"] = _cap(
                True,
                False,
                "dev 主进程 torch 无 XPU 后端，转写走 CPU（打包态运行环境的 xpu 轮不受影响）",
                "主进程 torch 无 XPU",
            )
        else:
            caps["funasr_gpu"] = _cap(
                True,
                True,
                "Intel XPU 后端可用（算子覆盖未经验证，首次真算以实况为准）",
                "Intel XPU",
            )
        caps["indextts2_gpu"] = _cap(
            True, True, "Intel XPU 后端（算子覆盖未经验证）", "Intel XPU",
        )
        if (separation_ort or {}).get("gpu") and (separation_ort or {}).get("backend") == "dml":
            caps["vocal_separation_gpu"] = _cap(
                True, True,
                "DirectML EP（Intel；首次真分离以任务回执为准）",
                "Intel DirectML",
            )
    return {
        "tier": tier,
        "tier_label": tier_label,
        "vendor": vendor,
        "gpu_name": name,
        "memory_total_mb": memory_total_mb,
        "max_cuda_version": max_cuda_version,
        "cuda_runtime_installed": cuda_runtime_installed,
        "torch_device": "xpu" if intel_xpu else ("cuda" if is_nvidia else "cpu"),
        "caps": caps,
        "driver_guidance": driver_guidance,
        "recommendation": recommendation,
    }


def prefetch() -> None:
    """启动预热：torch 探针（import torch + 一次真算）在一台机器上实测 4.5s。

    system.health 的档位结论要它，dev 态分析也要它。以前这 4.5s 全压在第一次
    ``system.health`` 上（真机 2026-12-05 实测 5.3s 的慢查询，还顺手把只读小池
    排满）。启动时后台先付一次，界面首开与后来的分析都直接命中进程内缓存。
    """
    with contextlib.suppress(Exception):
        _service_torch_state()
