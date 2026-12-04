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


#: funasr 1.4.16 的聚类硬门槛（嵌入 <20 全判 0 号说话人、忽略指定人数）。本文件
#: 是独立脚本（venv 里不 import dramaclip），与主进程 diarize 模块的
#: install_small_sample_clustering 镜像同一套语义——改哪边都要同步另一边。
_SMALL_SAMPLE_MIN_EMBEDDINGS = 20

# 自动估人数的多 k 选优（与主进程 diarize._auto_k_labels 同语义）：候选 k 各聚
# 一次，先过「全量 vs 80% 子集」的 ARI 一致性、轮廓系数、簇心余弦三道闸，再在
# 过关的档里按轮廓系数挑；都过不了就承认分不开（回单一说话人）。
_AUTO_K_MAX = 5
_AUTO_K_MIN_STABILITY = 0.45
_AUTO_K_MIN_SILHOUETTE = 0.15
_AUTO_K_MAX_CENTROID_COS = 0.85
_AUTO_K_MIN_SHARE = 0.08
_AUTO_K_MIN_SIZE = 2
_AUTO_K_ABSORB_SHARE = 0.12
_AUTO_K_SAMPLE = 300
_AUTO_K_TRIALS = 3
_AUTO_K_TIE = 0.03
_AUTO_K_MAX_EMBEDDINGS = 1500


def _stability(X: Any, k: int, spectral: Any, rng: Any) -> tuple[float, Any | None]:
    import numpy as np
    from sklearn.metrics import adjusted_rand_score

    n = int(X.shape[0])
    try:
        full = np.asarray(spectral(X, k))
    except Exception:  # noqa: BLE001 - 单档 k 失败不拖累其它档
        return 0.0, None
    if full.shape[0] != n or len(np.unique(full)) < 2:
        return 0.0, None
    # 有人只占一两条：零星几句自立门户不算角色
    floor = max(_AUTO_K_MIN_SIZE, int(round(n * _AUTO_K_MIN_SHARE)))
    if int(np.unique(full, return_counts=True)[1].min()) < floor:
        return 0.0, None
    scores: list[float] = []
    for _ in range(_AUTO_K_TRIALS):
        # 子样本要装得下两个「每人」，否则一致性没有信息量
        idx = rng.choice(n, min(n, max(int(n * 0.8), 2 * k)), replace=False)
        try:
            sub = np.asarray(spectral(X[idx], k))
        except Exception:  # noqa: BLE001
            continue
        if sub.shape[0] != len(idx) or len(np.unique(sub)) < 2:
            continue
        scores.append(float(adjusted_rand_score(full[idx], sub)))
    if not scores:
        return 0.0, None
    return float(np.mean(scores)), full


def _silhouette(X: Any, labels: Any) -> float:
    from sklearn.metrics import silhouette_score

    try:
        return float(silhouette_score(X, labels, metric="cosine"))
    except Exception:  # noqa: BLE001
        return -1.0


def _min_centroid_cos(X: Any, labels: Any) -> float:
    import numpy as np

    values = np.unique(labels)
    if len(values) < 2:
        return 1.0
    centroids = np.vstack([X[labels == value].mean(axis=0) for value in values])
    centroids = centroids / np.maximum(np.linalg.norm(centroids, axis=1, keepdims=True), 1e-8)
    similarity = centroids @ centroids.T
    return float(similarity[np.triu_indices(len(values), k=1)].min())


def _absorb_small(X: Any, labels: Any) -> Any | None:
    """占比过小的簇并回最像的大簇；只剩一簇时返回 None。"""
    import numpy as np

    n = int(X.shape[0])
    values, counts = np.unique(labels, return_counts=True)
    floor = max(_AUTO_K_MIN_SIZE, int(round(n * _AUTO_K_ABSORB_SHARE)))
    major = [int(value) for value, count in zip(values, counts, strict=True) if count >= floor]
    if len(major) == len(values):
        return labels
    if len(major) < 2:
        return None
    centroids = {
        value: X[labels == value].mean(axis=0) / max(
            float(np.linalg.norm(X[labels == value].mean(axis=0))), 1e-8
        )
        for value in major
    }
    out = np.array(labels, dtype="int")
    for index in np.nonzero(~np.isin(labels, major))[0]:
        vector = X[index] / max(float(np.linalg.norm(X[index])), 1e-8)
        out[index] = max(major, key=lambda value: float(vector @ centroids[value]))
    return out


def _auto_k_labels(X: Any, spectral: Any) -> Any | None:
    import numpy as np

    n = int(X.shape[0])
    rng = np.random.default_rng(0)
    # 每人至少三条嵌入才谈得上稳：n=6 只试 k=2，否则子样本每簇只剩一条
    k_max = min(_AUTO_K_MAX, n // 3)
    if k_max < 2:
        return None
    sample = X
    if n > _AUTO_K_SAMPLE:
        sample = X[np.sort(rng.choice(n, _AUTO_K_SAMPLE, replace=False))]
    candidates: list[tuple[float, int]] = []
    for k in range(2, k_max + 1):
        score, labels = _stability(sample, k, spectral, rng)
        if labels is None or score < _AUTO_K_MIN_STABILITY:
            continue
        silhouette = _silhouette(sample, labels)
        if silhouette < _AUTO_K_MIN_SILHOUETTE:
            continue
        if _min_centroid_cos(sample, labels) > _AUTO_K_MAX_CENTROID_COS:
            continue
        candidates.append((silhouette, k))
    if not candidates:
        return None
    candidates.sort(key=lambda item: (-item[0], -item[1]))
    best = candidates[0]
    for score, k in candidates[1:]:
        if score > best[0] - _AUTO_K_TIE:
            best = (max(best[0], score), k)
    try:
        labels = np.asarray(spectral(X, best[1]))
    except Exception as exc:  # noqa: BLE001
        logging.warning("自动估人数后聚类失败：%s", exc)
        return None
    if labels.shape[0] != n or len(np.unique(labels)) < 2:
        return None
    labels = _absorb_small(X, labels)
    if labels is None:
        return None
    values, counts = np.unique(labels, return_counts=True)
    order = [int(value) for value in values[np.argsort(-counts, kind="stable")]]
    remap = {old: new for new, old in enumerate(order)}
    return np.array([remap[int(label)] for label in labels], dtype="int")


def _install_small_sample_clustering(model: Any) -> None:
    """说话人聚类包装（worker 镜像，语义见主进程 diarize 模块的同名实现）。"""
    inner = getattr(model, "cb_model", None)
    if not callable(inner) or not (
        hasattr(inner, "spectral_cluster") and hasattr(inner, "kmeans_cluster")
    ):
        return

    def _cluster(
        X: Any, oracle_num: int | None = None, *, _backend: Any = inner
    ) -> Any:
        import numpy as np

        n = int(X.shape[0])
        if n < 2:
            return np.zeros(n, dtype="int")
        try:
            if oracle_num is not None and oracle_num > 0:
                return _backend.kmeans_cluster(X, min(int(oracle_num), n))
            if n <= _AUTO_K_MAX_EMBEDDINGS:
                labels = _auto_k_labels(X, _backend.spectral_cluster)
                if labels is not None:
                    return labels
        except Exception as exc:  # noqa: BLE001 - 聚类炸了不能拖死整段转写
            logging.warning("说话人聚类失败，回退单一说话人：%s", exc)
            return np.zeros(n, dtype="int")
        return _backend(X, oracle_num=oracle_num)

    model.cb_model = _cluster


def main() -> int:
    cfg = json.loads(sys.argv[1])
    real_stdout = os.dup(1)
    os.dup2(2, 1)
    sys.stdout = sys.stderr

    def _emit(obj: dict[str, Any]) -> None:
        os.write(real_stdout, (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))

    logging.getLogger("funasr").addFilter(_PuncFilter())

    from funasr import AutoModel  # noqa: PLC0415 - 本文件只在 venv 内运行

    requested = str(cfg.get("device") or "auto")
    device, probe_reason = _probe_device(requested)
    if requested == "cuda" and device != "cuda:0":
        _emit({"ready": False, "error": f"请求 CUDA 但探针失败：{probe_reason}"})
        return 1
    # 机器没有 CUDA 不算「试过 GPU 后失败」：fallback 只在真探针失败时为真。
    no_cuda = probe_reason.startswith("torch.cuda.is_available")
    fallback = bool(probe_reason) and requested != "cpu" and not no_cuda
    reason = probe_reason if fallback else ""
    kwargs = _build_kwargs(cfg, device)
    try:
        model = AutoModel(**kwargs)
    except Exception as exc:  # noqa: BLE001 - CUDA 类失败按请求语义处理
        if device == "cpu" or not _CUDA_PROBLEM.search(str(exc)):
            raise
        if requested == "cuda":
            _emit({"ready": False, "error": f"CUDA 加载失败：{type(exc).__name__}: {exc}"})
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
        if requested == "cpu" and actual != "cpu":
            _emit({"ready": False, "error": f"请求 CPU 但 funasr 把模型落在 {actual}"})
            return 1
        if device.startswith("cuda") and actual != "cuda":
            if requested == "cuda":
                _emit({
                    "ready": False,
                    "error": f"请求 CUDA 但 funasr 把模型落在 {actual}（静默回退）",
                })
                return 1
            fallback = True
            reason = f"funasr 把模型落在 {actual}"
        device = actual

    _emit({
        "ready": True,
        "device": device,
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
