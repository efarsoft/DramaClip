"""funasr ASR worker：在隔离 venv（tts-venv，Python 3.11 + torch + funasr）内运行。

协议（stdout 逐行 JSON，stdin 同；与 indextts_worker 同构）：
  就绪行: {"ready": true, "device": "cuda"|"cpu"}
  请求:   {"id": "...", "kwargs": {"input": "wav路径", ...funasr generate 参数}}
  应答:   {"id": "...", "ok": true, "raw": [...]} 或 {"id": "...", "ok": false, "error": "..."}

一次加载模型常驻——paraformer+vad+CAM++ 加载分钟级，逐请求重建进程完全不可
接受；进程生命周期由主进程桥（transcriber._FunasrWorker）持有，service_app
退出时统一 shutdown。库的进度/警告 print 走 stdout 会污染 JSON 协议，import
funasr 前把 fd 1 换成 stderr，协议行用保存的真 stdout 写（indextts_worker 同
一招）。构造参数经 argv[1] 传 JSON（模型目录含空格也安全）。
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from pathlib import Path
from typing import Any

_CUDA_PROBLEM = re.compile(r"cublas|cudnn|cudart|cuda|gpu|int8 compute type", re.I)

# 与主进程 transcriber._PUNC_FALSE_ALARM 同一条假警报（paraformer 挂 spk 不挂
# punc 时 funasr 每次请求打一条 error）——worker 里没有那套 logger 过滤，这里
# 按同款原文过滤，stderr 只留真警告。
_PUNC_FALSE_ALARM = "Missing punc_model, which is required by spk_model."


try:
    from dramaclip.engines.tts.workers.probe_torch import (
        probe_device as _probe_pkg,
    )

    _probe_impl = _probe_pkg
except ImportError:  # venv 按路径执行/冻结态：包源码不在盘上，走同目录兄弟模块
    from probe_torch import probe_device as _probe_sibling

    _probe_impl = _probe_sibling


def _probe_device(device: str) -> tuple[str, str]:
    """返回 (实际设备, 原因)。显式承诺的探针失败由调用方直接判失败。

    gpu/auto 按厂商优先级试全链（cuda → xpu）；cpu 恒 CPU；单后端请求只试该线。
    实现单源在 probe_torch（见其模块文档）；funasr 的 cuda 返回 "cuda:0"（模型
    移位要整卡名），stderr 提示照旧。"""
    return _probe_impl(device, cuda_label="cuda:0", stderr_note=True)


def _model_device(model: Any) -> str | None:
    """模型真实落点：参数设备是物理证据，funasr 解析后的 kwargs.device 是退路。

    与 transcriber._model_device 同一判据（worker 进程不能 import dramaclip）。
    """
    inner = getattr(model, "model", model)
    parameters = getattr(inner, "parameters", None)
    if callable(parameters):
        try:
            first = next(parameters())
        except (StopIteration, TypeError):
            first = None
        kind = getattr(getattr(first, "device", None), "type", None)
        if kind in {"cuda", "xpu", "cpu"}:
            return str(kind)
    resolved = getattr(model, "kwargs", None)
    if isinstance(resolved, dict):
        value = str(resolved.get("device") or "")
        if value:
            if value.startswith("cuda"):
                return "cuda"
            if value.startswith("xpu"):
                return "xpu"
            return "cpu"
    return None


def _device_contract_error(
    requested: str, probed: str, actual: str | None = None
) -> str | None:
    """显式后端承诺的 fail-closed 判据；auto/gpu 的 CPU 回退由调用方记账。"""
    expected = {"cuda": "cuda:0", "xpu": "xpu", "cpu": "cpu"}.get(requested)
    if expected is not None and probed != expected:
        return f"请求 {requested.upper()} 但探针返回 {probed}"
    if requested == "gpu" and probed == "cpu":
        return "请求 GPU 但探针返回 cpu"
    if actual is None:
        return None
    if requested == "cpu" and actual != "cpu":
        return f"请求 CPU 但 funasr 把模型落在 {actual}"
    if requested == "cuda" and actual != "cuda":
        return f"请求 CUDA 但 funasr 把模型落在 {actual}（静默回退）"
    if requested == "xpu" and actual != "xpu":
        return f"请求 XPU 但 funasr 把模型落在 {actual}（静默回退）"
    if requested == "gpu" and actual == "cpu":
        return "请求 GPU 但 funasr 把模型落在 cpu（静默回退）"
    return None


def _probe_outcome(
    requested: str, probed: str, reason: str
) -> tuple[str, bool]:
    """返回 (resolved, fallback)；GPU 不可用不等于试过 GPU 后失败。"""
    if probed != "cpu":
        return ("cuda" if probed.startswith("cuda") else "xpu"), False
    if requested == "cpu" or not reason:
        return "cpu", False
    lines = (
        ("xpu",)
        if requested.startswith("xpu")
        else ("cuda",)
        if requested in ("cuda", "dml")
        else ("cuda", "xpu")
    )
    details = [part.strip() for part in reason.replace(";", "；").split("；") if part.strip()]
    for line, detail in zip(lines, details, strict=False):
        if "is_available() = False" not in detail:
            return line, True
    return "cpu", False


def _build_kwargs(cfg: dict[str, Any], device: str) -> dict[str, Any]:
    """与主进程两引擎的 _ensure_model 同一套构造语义（镜像实现，别分叉）。"""
    if cfg["engine"] == "sensevoice":
        model = cfg.get("model") or "iic/SenseVoiceSmall"
        return {"model": model, "device": device}
    model = cfg.get("model") or (
        "iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
    )
    kwargs: dict[str, Any] = {"model": model, "disable_update": True, "device": device}
    spk_dir = cfg.get("spk_model_dir")
    if spk_dir:
        vad_dir = cfg.get("vad_model_dir")
        # funasr 的 diarization 必须挂 vad_model（嵌入按语音区间提取）；spk_mode
        # 显式走 vad_segment（punc_segment 要标点模型，不装会先打 error 再自改）。
        kwargs["vad_model"] = str(vad_dir) if vad_dir else "fsmn-vad"
        spk = Path(spk_dir)
        if spk.is_dir():
            kwargs["spk_model"] = str(spk)
            weight = spk / "campplus_cn_common.bin"
            if weight.is_file():
                # funasr 本地目录加载把权重名硬编码成 model.pt；CAM++ 的实名经
                # 组件通道 init_param 指路，不能放顶层（会把权重喂给主模型）。
                kwargs["spk_kwargs"] = {"init_param": str(weight)}
        else:
            kwargs["spk_model"] = "cam++"
        kwargs["spk_mode"] = "vad_segment"
    return kwargs


def _plain(value: Any) -> Any:
    """funasr 返回值里的 ndarray/对象 → JSON 可序列化（时间戳数组是 ndarray 常客）。"""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if value is None or isinstance(value, (str, bool, int, float)):
        return value
    tolist = getattr(value, "tolist", None)
    if tolist is not None:
        return _plain(tolist())
    return str(value)


# 聚类算法与主进程共用 analysis/clustering.py；包源码不可用时从同目录兄弟文件加载。
try:
    from dramaclip.engines.analysis import clustering as _clustering_pkg
except ImportError:  # venv 按路径执行/冻结态：包源码不在盘上
    import clustering as _clustering_sibling

    _clustering: Any = _clustering_sibling
else:
    _clustering = _clustering_pkg

_AUTO_K_MAX_EMBEDDINGS = _clustering._AUTO_K_MAX_EMBEDDINGS
_FUNASR_MIN_EMBEDDINGS = _clustering._FUNASR_MIN_EMBEDDINGS
_SMALL_SAMPLE_MIN_EMBEDDINGS = _FUNASR_MIN_EMBEDDINGS
_install_small_sample_clustering = _clustering.install_small_sample_clustering


def main() -> int:
    cfg = json.loads(sys.argv[1])
    real_stdout = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def _emit(obj: dict[str, Any]) -> None:
        os.write(real_stdout, (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    logging.getLogger("funasr").addFilter(_PuncFilter())

    try:
        from funasr import AutoModel  # noqa: PLC0415 - 本文件只在 venv 内运行
    except Exception as exc:  # noqa: BLE001 - 依赖缺失要回协议，别只留 traceback
        _emit({"ready": False, "error": f"依赖导入失败：{type(exc).__name__}: {exc}"})
        return 1

    requested = str(cfg.get("device") or "auto")
    device, probe_reason = _probe_device(requested)
    contract_error = _device_contract_error(requested, device)
    if contract_error:
        _emit({"ready": False, "error": contract_error})
        return 1
    resolved_device, fallback = _probe_outcome(requested, device, probe_reason)
    reason = probe_reason if fallback else ""
    kwargs = _build_kwargs(cfg, device)
    try:
        model = AutoModel(**kwargs)
    except Exception as exc:  # noqa: BLE001 - CUDA 类失败按请求语义处理
        if device == "cpu" or not _CUDA_PROBLEM.search(str(exc)):
            raise
        if requested in ("cuda", "gpu", "xpu"):
            _emit({
                "ready": False,
                "error": f"{requested.upper()} 加载失败：{type(exc).__name__}: {exc}",
            })
            return 1
        print(f">> CUDA 加载失败回退 CPU: {str(exc)[:160]}", file=sys.stderr)
        device = "cpu"
        fallback = True
        reason = f"{type(exc).__name__}: {exc}"
        kwargs["device"] = device
        model = AutoModel(**kwargs)

    _install_small_sample_clustering(model)

    actual = _model_device(model)
    if actual is not None:
        contract_error = _device_contract_error(requested, device, actual)
        if contract_error:
            _emit({"ready": False, "error": contract_error})
            return 1
        if actual == "cpu" and (device.startswith("cuda") or device.startswith("xpu")):
            fallback = True
            reason = f"funasr 把模型落在 {actual}"
        elif actual != "cpu":
            resolved_device = actual
        device = actual
    elif requested in ("cuda", "xpu", "gpu"):
        _emit({
            "ready": False,
            "error": f"请求 {requested.upper()} 但无法确认模型的实际落点",
        })
        return 1

    _emit({
        "ready": True,
        "device": device,
        "resolved": resolved_device,
        "requested": requested,
        "fallback": fallback,
        "reason": reason,
    })
    request: dict[str, Any] = {}
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            raw = model.generate(**request["kwargs"])
            _emit({"id": request.get("id"), "ok": True, "raw": _plain(raw)})
        except Exception as exc:  # noqa: BLE001 - 单次转写失败按应答回传，不炸 worker
            _emit({
                "id": request.get("id"),
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            })
    return 0


class _PuncFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return _PUNC_FALSE_ALARM not in record.getMessage()


if __name__ == "__main__":
    raise SystemExit(main())
