"""SenseVoice 引擎（funasr）：含 VAD 与情绪标签。

自 transcriber.py 拆出（拆分专项）：依赖 common（设备解析、文本简化）
与 funasr（worker 桥）。_parse_sensevoice 按字级时间戳产出 words
（P2-11：此前合并成单段丢弃字戳，OCR 融合的字级对齐条件永远不满足，
SenseVoice 用户白白失去分行/取字幕窗能力，整集回落纯 ASR）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.engines.analysis.asr.common import (
    _CUDA_PROBLEM,
    _LOGGER,
    _adopt_loaded_device,
    _group_by_gap,
    _probe_cuda_op,
    _report_from_state,
    _resolve_torch_device,
    simplify,
)
from dramaclip.engines.analysis.asr.funasr import (
    _FunasrWorker,
    _inproc_funasr,
    _spawn_funasr_worker,
)
from dramaclip.engines.analysis.models import AsrSegment, WordSpan
from dramaclip.infra import compute

_SENTENCE_GAP_S = 0.6  # 句级分组：与 paraformer 同一间隙阈值


class SenseVoiceEngine:
    """SenseVoice（funasr，含 VAD 与情绪标签）。依赖较重（torch），按需安装。"""

    supports_diarization = False  # 情绪有通道，说话人没有：接了分离模型再改声明
    supports_hotwords = False  # 没有热词槽位：给它传热词是明确拒绝，不是悄悄丢

    def __init__(
        self, model_dir: Path | None = None, *, models_dir: Path | None = None,
        device: str = "auto",
    ) -> None:
        resolved = model_dir if model_dir is not None else (
            models_dir / "asr" / "iic" / "SenseVoiceSmall" if models_dir is not None else None
        )
        self._model_dir = resolved
        self._requested = compute.normalize_requested(device)
        self._model: Any = None
        self._resolved_device: str | None = None
        self._actual_device: str | None = None
        self._fallback_reason = ""

    @property
    def name(self) -> str:
        return "sensevoice"

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        if hotwords.strip():
            raise ValueError(
                "SenseVoice 不支持热词：请切换到 Paraformer，或关闭热词后重试"
            )
        model = self._ensure_model()
        raw = model.generate(
            input=str(wav_path),
            cache={},
            language=language,
            output_timestamp=True,
        )
        return _parse_sensevoice(raw)

    def _ensure_model(self) -> Any:
        if self._model is None:
            auto_model = _inproc_funasr()
            if auto_model is None:
                self._model = self._venv_model()
                return self._model
            device = _resolve_torch_device(self._requested)
            self._resolved_device = compute.device_kind(device)
            if device.startswith("cuda") or device.startswith("xpu"):
                problem = _probe_cuda_op(device)
                if problem:
                    if self._requested in ("cuda", "gpu", "xpu"):
                        raise compute.ComputeUnavailableError(
                            f"SenseVoice 请求 {self._requested}，但 {device} 不可计算：{problem}"
                        )
                    _LOGGER.warning("SenseVoice GPU 探针失败回退 CPU：%s", problem)
                    self._actual_device = "cpu"
                    self._fallback_reason = problem
                    device = "cpu"
            if device == "cpu" and self._requested in ("cuda", "gpu", "xpu"):
                # 承诺/钉子在拉起 funasr 之前拦：不许静默落 CPU
                raise compute.ComputeUnavailableError(
                    f"SenseVoice 请求 {self._requested}，本机没有可用的 GPU 线路"
                )
            kwargs: dict[str, Any] = {"model": str(self._model_dir) if (
                self._model_dir is not None and self._model_dir.is_dir()
            ) else "iic/SenseVoiceSmall", "device": device}
            try:
                self._model = auto_model(**kwargs)
            except Exception as exc:  # noqa: BLE001 - CUDA 类失败按请求语义处理
                if device == "cpu" or not _CUDA_PROBLEM.search(str(exc)):
                    raise
                if self._requested in ("cuda", "gpu"):
                    raise compute.ComputeUnavailableError(
                        f"SenseVoice 请求 {self._requested}，加载失败：{type(exc).__name__}: {exc}"
                    ) from exc
                _LOGGER.warning("SenseVoice CUDA 加载失败回退 CPU：%s", str(exc)[:160])
                self._actual_device = "cpu"
                self._fallback_reason = f"{type(exc).__name__}: {exc}"
                kwargs["device"] = "cpu"
                self._model = auto_model(**kwargs)
            else:
                self._actual_device, reason = _adopt_loaded_device(
                    "SenseVoice", self._requested, device, self._model
                )
                if reason:
                    self._fallback_reason = reason
                elif not self._fallback_reason:
                    self._resolved_device = self._actual_device
        return self._model

    def compute(self) -> compute.ComputeReport | None:
        return _report_from_state(
            "asr.funasr",
            self._requested,
            self._actual_device,
            self._fallback_reason,
            self._resolved_device,
        )

    def close(self) -> None:
        """退役 FunASR worker 或释放进程内模型引用；重复调用安全。"""
        model, self._model = self._model, None
        self._resolved_device = None
        self._actual_device = None
        self._fallback_reason = ""
        if isinstance(model, _FunasrWorker):
            model.close()

    def _venv_model(self) -> _FunasrWorker:
        """冻结/无 ml 态：本地智能运行环境里的 funasr worker（构造语义 worker 端镜像）。"""
        model_id = (
            str(self._model_dir)
            if self._model_dir is not None and self._model_dir.is_dir()
            else "iic/SenseVoiceSmall"
        )
        worker = _spawn_funasr_worker({
            "engine": "sensevoice",
            "model": model_id,
            "device": self._requested,
        })
        self._adopt_worker_hello(worker)
        _LOGGER.info("SenseVoice 走本地运行环境 worker（device=%s）", worker.device)
        return worker

    def _adopt_worker_hello(self, worker: _FunasrWorker) -> None:
        """worker 就绪行是运行态唯一证据：父进程曾把 device 读出来又丢了。"""
        hello = worker.ready
        self._resolved_device = compute.device_kind(
            str(hello.get("resolved") or worker.device)
        )
        self._actual_device = compute.device_kind(worker.device)
        self._fallback_reason = (
            str(hello.get("reason") or "") if hello.get("fallback") else ""
        )


def _parse_sensevoice(
    raw: list[dict[str, Any]], sentence_gap_s: float = _SENTENCE_GAP_S
) -> list[AsrSegment]:
    """funasr 输出 [{text, timestamp:[[beg_ms,end_ms], ...]}]（时间戳按字/词分组）。

    每个字保留 WordSpan（P2-11）：OCR 融合的字级对齐只认带 words 的段；
    句级分组与 paraformer 同款按跨度间隙切，文本走 simplify 归一。
    """
    segments: list[AsrSegment] = []
    for item in raw:
        timestamps = item.get("timestamp") or []
        text_chunks = str(item.get("text", "")).split()
        if not timestamps:
            continue
        chars: list[tuple[str, float, float]] = []
        for cursor, span in enumerate(timestamps):
            # 解包守卫与 _parse_paraformer 同款：畸形行（≠2 元素）跳过而不是
            # ValueError: too many values to unpack 炸掉整集。
            if not isinstance(span, (list, tuple)) or len(span) != 2:
                continue
            beg_ms, end_ms = span
            chunk = text_chunks[cursor] if cursor < len(text_chunks) else ""
            if chunk:
                chars.append((chunk, beg_ms / 1000, end_ms / 1000))
        words = [
            WordSpan(start=beg, end=end, word=chunk) for chunk, beg, end in chars
        ]
        for run in _group_by_gap(words, sentence_gap_s):
            segments.append(
                AsrSegment(
                    start=run[0].start,
                    end=run[-1].end,
                    text=simplify("".join(w.word for w in run)),
                    words=list(run),
                )
            )
    return segments
