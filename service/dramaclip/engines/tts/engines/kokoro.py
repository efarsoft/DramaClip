"""Kokoro 本地 TTS 引擎（82M v1.1-zh，24kHz）。
"""

from __future__ import annotations

import importlib.util
import logging
import threading
from pathlib import Path
from typing import Any

from dramaclip.engines.tts.base import EngineCaps
from dramaclip.engines.tts.text_split import split_long_text
from dramaclip.infra import compute, runtime_copy
from dramaclip.infra.model_manager import worker_bridge
from dramaclip.infra.paths import resolve_data_dir

_SAMPLE_RATE = 24000

#: 模型加载判据文件（与 registry._REQUIREMENTS 的 kokoro 条目同口径的引擎侧副本：
#: is_available 只做「在不在」的轻探测，不逐文件核对——那是 registry.verify 的活）。
_REQUIRED_FILES = ("config.json", "kokoro-v1_1-zh.pth")


def _venv_kokoro_installed() -> bool:
    """本地智能运行环境的 kokoro 组判据（零探针文件检查，同 funasr 组哲学）。"""
    venv = resolve_data_dir() / "runtimes" / "tts-venv"
    return (venv / "Lib" / "site-packages" / "kokoro" / "__init__.py").is_file()


def _findable(name: str) -> bool:
    """find_spec 的容错版：父包不存在时 find_spec 会抛 ImportError 而不是返回 None。"""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _kokoro_importable() -> bool:
    """进程内 kokoro 可用（dev ml 组/测试桩）；测试经 monkeypatch 本函数切分支。

    只探 kokoro 不够：kokoro 只声明 misaki[en]，而中文合成走
    ``KPipeline(lang_code="z")`` → ``misaki.zh``，它要 ordered-set / cn2an /
    pypinyin-dict。缺 zh extra 时进程内必死在 ``from ordered_set import
    OrderedSet``（2026-12-10 实锤），此时应当退回 tts-venv worker（那条路装的是
    misaki[zh]），而不是把一条 ModuleNotFoundError 当成引擎结论抛给自检。
    """
    return _findable("kokoro") and _findable("misaki.zh")


class KokoroEngine:
    """实现 TtsEngine 协议（duck typing）。

    双路径装配（E-2，与 transcriber 的 funasr 同款）：进程内 kokoro 可用
    （dev ml 组/测试桩）走 KPipeline 直呼；不可用（打包态）走 tts-venv 的
    kokoro worker——切块留主进程（split_long_text 单一真相），整块列表一次
    请求，拼接落盘在 worker 端 numpy 完成。
    """

    def __init__(self, model_dir: Path, device: str = "auto") -> None:
        self._model_dir = model_dir
        # "xpu" 是解析结果不是请求项（dml 同款口径），不经 normalize 词汇
        self._device = device if device.startswith("xpu") else compute.normalize_requested(device)
        self._pipeline: Any | None = None
        self._worker: worker_bridge.VenvWorker | None = None
        self._hello: dict[str, Any] | None = None
        self._actual_device: str | None = None
        self._fallback_reason = ""
        self._loaded = False
        self._lock = threading.Lock()

    @property
    def name(self) -> str:
        return "kokoro"

    def capabilities(self) -> EngineCaps:
        available, reason = self.is_available()
        return EngineCaps(
            sample_rate=_SAMPLE_RATE,  # sf.write 的落盘采样率，与合成输出同源
            supports_cloning=False,  # 固定音色表（voices/*.pt），无参考音频入口
            supports_emotion=False,
            # 量自 KPipeline.__call__ 签名：speed: Number = 1
            speed_control="native",
            available=available,
            reason=reason,
        )

    def is_available(self) -> tuple[bool, str]:
        if not _kokoro_importable() and not _venv_kokoro_installed():
            return False, runtime_copy.missing_runtime(
                "Kokoro", detail="隔离运行环境里没有 kokoro 这一组依赖"
            )
        missing = [
            name for name in _REQUIRED_FILES if not (self._model_dir / name).is_file()
        ]
        if missing:
            return False, f"缺模型：{self._model_dir} 下没有 {', '.join(missing)}（先下载或导入）"
        return True, "模型就绪"

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        voice_pt = self._resolve_voice(voice)

        # B7 长文本：先按统一规则切块（kokoro 的 pipeline 内部也切，但它按 '\n+' 切，
        # 对无换行的长段是一次整段推理——显式切块让超长文本的内存与耗时可控）。
        chunks, dropped = split_long_text(text)
        pieces = chunks if len(chunks) > 1 else [text]
        if dropped:
            logging.getLogger(__name__).info(
                "kokoro 长文本切分丢弃 %d 个空块（%d 块合成）", dropped, len(pieces)
            )

        if _kokoro_importable():
            self._synthesize_inproc(pieces, voice_pt, out_path)
        else:
            self._synthesize_worker(pieces, voice_pt, out_path)
        return out_path

    def _synthesize_inproc(self, pieces: list[str], voice_pt: Path, out_path: Path) -> None:
        import numpy as np
        import soundfile as sf

        pipeline = self._ensure_pipeline()
        segments: list[Any] = []
        with self._lock:
            for piece in pieces:
                for _gs, _ps, audio in pipeline(piece, voice=str(voice_pt)):
                    segments.append(np.asarray(audio))
        audio_np = (
            np.concatenate(segments) if segments else np.zeros(0, dtype="float32")
        )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        sf.write(str(out_path), audio_np, _SAMPLE_RATE)

    def _synthesize_worker(self, pieces: list[str], voice_pt: Path, out_path: Path) -> None:
        with self._lock:
            worker = self._ensure_worker()
            msg = worker.request({
                "kwargs": {
                    "pieces": pieces,
                    "voice_pt": str(voice_pt),
                    "out": str(out_path),
                },
            })
        if not msg.get("ok"):
            raise RuntimeError(f"kokoro 合成失败: {msg.get('error')}")

    def _ensure_worker(self) -> worker_bridge.VenvWorker:
        if self._worker is not None:
            return self._worker
        from dramaclip.engines.tts.workers import kokoro_worker

        self._worker = worker_bridge.spawn_venv_worker(
            Path(kokoro_worker.__file__),
            {"model_dir": str(self._model_dir), "device": self._device},
        )
        self._hello = dict(self._worker.ready or {})
        return self._worker

    def _resolve_voice(self, voice: str) -> Path:
        """音色 → voices/<name>.pt。**找不到就报错，不换 zf_001**。

        静默回退等于「选了一件、听到另一件」：出片后才发现人设声音变了，
        而界面上的记录还写着用户挑的那一把。旧库残留值靠音色库回填成卡来收口。
        """
        voice_name = voice or "zf_001"
        voice_pt = self._model_dir / "voices" / f"{voice_name}.pt"
        if not voice_pt.is_file():
            raise ValueError(
                f"Kokoro 没有音色「{voice_name}」（{voice_pt.name} 不在模型的 voices/ 里）"
                "——不静默改用 zf_001，请换一个音色或在音色库里选一张卡"
            )
        return voice_pt

    def _ensure_pipeline(self) -> Any:
        if self._loaded:
            return self._pipeline
        import torch  # noqa: PLC0415
        from kokoro import KPipeline  # noqa: PLC0415
        from kokoro.model import KModel  # noqa: PLC0415

        from dramaclip.engines.tts.workers.probe_torch import (  # noqa: PLC0415
            probe_device,
        )

        target, probe_reason = probe_device(self._device)
        if self._device == "gpu" and target not in ("cuda", "xpu"):
            raise compute.ComputeUnavailableError(
                f"Kokoro 请求 gpu，探针失败：{probe_reason or '未知原因'}"
            )
        with self._lock:
            if self._loaded:
                return self._pipeline
            config = self._model_dir / "config.json"
            weights = self._model_dir / "kokoro-v1_1-zh.pth"
            kmodel = KModel(config=str(config), model=str(weights))
            kmodel = kmodel.to(torch.device(target)).eval()
            pipeline = KPipeline(lang_code="z", model=kmodel)
            self._pipeline = pipeline
            self._actual_device = target
            if (
                self._device == "auto"
                and target == "cpu"
                and probe_reason
                and not probe_reason.startswith("torch.cuda.is_available")
            ):
                self._fallback_reason = probe_reason
            self._loaded = True
        return self._pipeline

    def compute(self) -> compute.ComputeReport | None:
        hello = self._hello
        if hello is not None:
            actual = compute.device_kind(str(hello.get("device") or ""))
            fallback = bool(hello.get("fallback"))
            requested = str(hello.get("requested") or self._device)
            reason = str(hello.get("reason") or "")
        elif self._actual_device is not None:
            actual = self._actual_device
            fallback = bool(self._fallback_reason)
            requested = self._device
            reason = self._fallback_reason
        else:
            return None
        if actual.startswith("xpu") or requested.startswith("xpu"):
            resolved = "cpu" if actual == "cpu" else "xpu"
        else:
            resolved = "cuda" if fallback or actual == "cuda" else "cpu"
        return compute.ComputeReport(
            component="tts.kokoro",
            requested=requested,
            resolved=resolved,
            actual=actual,
            fallback=fallback,
            reason=reason,
        )
