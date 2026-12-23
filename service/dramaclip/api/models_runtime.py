"""模型运行时资产的安装/状态接口：llama.cpp 与 audio.cpp。"""

from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.job_runner import first_active_job, launch_threaded_job
from dramaclip.api.model_errors import _ERR_IMPORT_PARAM, _ERR_MODEL_STATE
from dramaclip.transport.rpc import RpcDomainError


def _recommended_variant(component: str) -> str:
    """按已缓存显卡快照给出本机最合适的运行时变体；未就绪或探测失败返回空串。

    status 查询走非阻塞缓存，不能为了推荐变体再跑一次最长 20 秒的同步探测。
    """
    from dramaclip.infra import gpu
    from dramaclip.infra.model_manager import runtime_manifest

    try:
        snapshot = gpu.snapshot()
        if not snapshot.get("ready"):
            return ""
        raw = snapshot.get("adapters") or []
        adapters = [a for a in raw if isinstance(a, dict)] if isinstance(raw, list) else []
        module = runtime_manifest._module(component)  # noqa: SLF001 - 与安装共用同一张变体表
        return str(
            module.variant_for(
                adapters,
                str(snapshot.get("max_cuda_version") or ""),
                str(snapshot.get("compute_cap") or ""),
            )
        )
    except Exception:  # noqa: BLE001 - 状态查询不能因显卡探测失败而整体报错
        return ""


#: 在线安装类运行时的展示名与作业/线程命名。选档门槛、归档与解压差异仍在各资产模块。
_RUNTIME_SPECS: dict[str, dict[str, str]] = {
    "llama.cpp": {
        "label": "视觉运行时",
        "job_type": "llama_runtime",
        "job_ref": "llama-runtime",
    },
    "audio.cpp": {
        "label": "语音运行时",
        "job_type": "audiocpp_runtime",
        "job_ref": "audiocpp-runtime",
    },
}


def _needs_variant_change(state: dict[str, Any], desired: str) -> bool:
    """已装变体与目标变体不一致时需要重装（内置 CPU 基础版升级 / 换档 / 驱动变化）。

    无安装标记（手动放置）不算：无法判断它是什么档，不覆盖。
    """
    installed_variant = str(state.get("variant") or "")
    return bool(installed_variant and desired and installed_variant != desired)


def _runtime_status(context: AppContext, component: str) -> dict[str, Any]:
    """audio.cpp / llama.cpp 共用的安装状态组装。"""
    from dramaclip.infra.model_manager import runtime_manifest

    module = runtime_manifest._module(component)  # noqa: SLF001 - 与安装共用同一资产模块
    status: dict[str, Any] = {
        "installed": module.installed(context.data_dir),
        "exe": str(module.server_exe(context.data_dir)),
        "recommended_variant": _recommended_variant(component),
        **module.marker_state(context.data_dir),
    }
    # 离线包提示：告诉界面本机应下载/导入哪个目录与哪些归档（网盘按 组件/版本/变体 分目录）。
    target = str(status.get("recommended_variant") or status.get("variant") or "")
    if target:
        try:
            manifest = runtime_manifest.manifest_for(component, target)
            status["target_version"] = str(manifest.get("version") or "")
            status["target_files"] = [
                str(entry.get("filename") or "")
                for entry in manifest.get("files") or []
                if entry.get("filename")
            ]
        except ValueError:
            pass
    return status


def llama_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """视觉推理运行时（llama.cpp）安装状态。"""
    return _runtime_status(context, "llama.cpp")


def audiocpp_status(context: AppContext, _params: dict[str, Any]) -> dict[str, Any]:
    """语音运行时（audio.cpp）安装状态。"""
    return _runtime_status(context, "audio.cpp")


def _runtime_install(
    context: AppContext, params: dict[str, Any], component: str
) -> dict[str, Any]:
    """audio.cpp / llama.cpp 共用的变体校验、去重判断与安装作业启动。

    缺省按显卡自动选档（透传给资产模块内部探测，保留厂商原因文案）；
    ``params.variant`` 显式指定时先过该组件白名单再透传，用于 GPU 变体在本机
    崩溃后手动换装官方 CPU 构建。已装同一变体不重复下载，换档才重装。
    """
    from dramaclip.infra.model_manager import runtime_manifest

    spec = _RUNTIME_SPECS[component]
    label = spec["label"]
    module = runtime_manifest._module(component)  # noqa: SLF001

    raw_variant = str((params or {}).get("variant") or "").strip()
    if raw_variant:
        valid_variants = module.variants()
        if raw_variant not in valid_variants:
            raise RpcDomainError(
                _ERR_IMPORT_PARAM,
                f"未知{label}变体：{raw_variant}"
                f"（可选：{'、'.join(valid_variants)}）",
            )
        desired = raw_variant
    else:
        desired = runtime_manifest.variant_for_machine(component)

    state = module.marker_state(context.data_dir)
    installed = module.installed(context.data_dir)
    if installed and not _needs_variant_change(state, desired):
        raise RpcDomainError(_ERR_MODEL_STATE, f"{label}已就绪")
    active = first_active_job(context, spec["job_type"])
    if active is not None:
        raise RpcDomainError(_ERR_MODEL_STATE, "已有安装任务进行中，请等待完成或取消")

    def _install(job_id: str, cancel_event: threading.Event) -> str:
        install_kwargs: dict[str, Any] = {}
        # 仅显式换档时透传 variant；自动路径保持 install 内部探测，也兼容不接受
        # variant 形参的安装替身/旧调用。
        if raw_variant:
            install_kwargs["variant"] = raw_variant
        result = module.install(
            context.data_dir,
            cancel=cancel_event,
            on_progress=lambda percent, stage: context.job_store.set_progress(
                job_id, float(percent), stage
            ),
            **install_kwargs,
        )
        return (
            f"{label}安装完成（{result['variant']}，{result['tag']}）："
            f"{result.get('variant_reason', '')}"
        )

    job_id = launch_threaded_job(
        context,
        job_type=spec["job_type"],
        ref_id=spec["job_ref"],
        thread_prefix=spec["job_ref"],
        work=_install,
        failure_message=_failure_with_origin,
    )
    return {"job_id": job_id}


def llama_install(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """下载/切换 llama.cpp 视觉推理运行时（可从内置 CPU 基础版升级，也可换装 CPU 兼容版）。"""
    return _runtime_install(context, params, "llama.cpp")


def audiocpp_install(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """下载/切换 audio.cpp 语音运行时变体（默认自动选档，可显式换档/换装 CPU）。"""
    return _runtime_install(context, params, "audio.cpp")


def runtime_import_local(context: AppContext, params: dict[str, Any]) -> dict[str, Any]:
    """从本地离线包导入 audio.cpp / llama.cpp 运行时（同步校验 + 解压安装）。"""
    from dramaclip.infra.model_manager import runtime_manifest

    component = str(params.get("component") or "").strip()
    if component not in runtime_manifest.COMPONENTS:
        raise RpcDomainError(
            _ERR_IMPORT_PARAM,
            f"未知运行时组件：{component or '(空)'}"
            f"（可选：{'、'.join(runtime_manifest.COMPONENTS)}）",
        )
    raw_path = str(params.get("path") or "").strip()
    if not raw_path:
        raise RpcDomainError(_ERR_IMPORT_PARAM, "请选择本地离线包目录或归档文件")
    variant = str(params.get("variant") or "").strip()
    if not variant:
        variant = runtime_manifest.variant_for_machine(component)
    try:
        return runtime_manifest.install_local(
            context.data_dir,
            component=component,
            variant=variant,
            source=Path(raw_path),
        )
    except ValueError as exc:
        raise RpcDomainError(_ERR_IMPORT_PARAM, str(exc)) from exc


def _root_cause(exc: BaseException) -> BaseException:
    """沿显式异常链（``raise ... from cause``）取最深处根因。

    只跟 ``__cause__`` 不跟 ``__context__``：后者常是处理异常时的次生报错，
    未必是真正原因。安装管道的下载失败正是 ``raise RuntimeError(...) from last``。
    """
    current = exc
    seen: set[int] = set()
    while current.__cause__ is not None and id(current.__cause__) not in seen:
        seen.add(id(current))
        current = current.__cause__
    return current


def _clip(text: str, limit: int = 200) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit] + "…"


def _install_hint(exc: BaseException, root: BaseException) -> str:
    """按根因类别给一句下一步；认不出就不灌通用建议（避免正确的废话）。"""
    if isinstance(exc, RuntimeError) and str(exc) == "已取消":
        return ""
    chain = [exc, root]
    text = " ".join(str(e) for e in chain).lower()

    errnos = {e.errno for e in chain if isinstance(e, OSError) and e.errno}
    if 28 in errnos or "no space left" in text or "磁盘" in text or "空间不足" in text:
        return "磁盘空间不足：清理安装目录所在磁盘后重试。"
    if 13 in errnos or "permission denied" in text or "拒绝访问" in text or "权限" in text:
        return "安装目录无写权限或被安全软件拦截：检查目录权限/杀软隔离后重试。"

    network_types = ("URLError", "HTTPError", "TimeoutError", "ConnectionError", "SSLError")
    if (
        any(type(e).__name__ in network_types for e in chain)
        or "全部源下载失败" in text
        or "timed out" in text
        or "connection" in text
        or "ssl" in text
    ):
        return "网络或下载源异常：检查网络/代理后重试，或改用离线安装包导入。"

    if (
        "sha256" in text
        or "校验失败" in text
        or "大小校验" in text
        or "truncated" in text
        or "zip" in text
        or "解压" in text
        or "corrupt" in text
    ):
        return "安装包可能下载不完整或已损坏：重新下载，或使用官方离线安装包导入。"

    if "解压后未找到" in text or "缺少有效 sha256" in text or "资产登记" in text:
        return "安装包与当前版本不匹配：更新到最新版后重新安装，或改用匹配的离线包。"

    return ""


def _failure_with_origin(exc: Exception) -> str:
    """作业 error：一句话现象 + 根因类型/文本 + 可执行建议 + 最内层业务帧。

    完整 traceback 由 ``job_runner`` 在线程顶层写入后端日志；作业卡不堆堆栈，
    但要保留第三方根因类型（下载/校验/解压/磁盘被外层话术压住时尤其重要）。
    """
    main = _clip(str(exc)) or type(exc).__name__
    parts: list[str] = [main]

    root = _root_cause(exc)
    if root is not exc:
        root_name = type(root).__name__
        root_text = _clip(str(root))
        # 外层常已用 f-string 把根因文本拼进主消息（如「全部源下载失败: {last}」），
        # 此时只补类型名，不重复整句。普通业务异常（无 cause、消息自解释）不追加
        # 类型名噪音，保持作业文案与旧契约一致。
        if root_text and root_text not in main:
            parts.append(f"底层原因（{root_name}）：{root_text}")
        elif root_name not in main:
            parts.append(f"底层异常：{root_name}")

    hint = _install_hint(exc, root)
    if hint:
        parts.append(hint)

    frames = [
        f for f in traceback.extract_tb(exc.__traceback__)
        if "dramaclip" in Path(f.filename).as_posix().lower()
    ]
    if frames:
        last = frames[-1]
        parts.append(
            f"出处：{Path(last.filename).name}:{last.lineno} {last.name}"
            "（完整堆栈见后端日志）"
        )
    return "；".join(parts)
