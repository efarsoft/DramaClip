"""引擎运行时：按设置懒构建并缓存 ASR 引擎单例（模型加载昂贵，进程内只加载一次）。"""

from __future__ import annotations

import importlib.util
import logging
import threading
from pathlib import Path

from dramaclip.engines.analysis.transcriber import (
    AsrEngine,
    AudiocppAsrEngine,
    DashscopeCloudAsrEngine,
    OpenaiCompatAsrEngine,
)
from dramaclip.infra import config
from dramaclip.infra.model_manager import registry
from dramaclip.infra.model_manager.builtin_specs import builtin_specs

_LOGGER = logging.getLogger(__name__)

_CLOUD_ASR_MODEL = "qwen-audio-3.1-asr-flash"


class AnalysisRuntime:
    """transcriber 等引擎的懒加载单例容器（构建锁保证并发首触只构建一次）。"""

    def __init__(
        self, settings: config.Settings, models_dir: Path, data_dir: Path | None = None
    ) -> None:
        self._settings = settings
        self._models_dir = models_dir
        self._data_dir = data_dir
        self._transcriber: AsrEngine | None = None
        self._fingerprint: str | None = None
        self._lock = threading.Lock()

    _INSTANCE_KEYS = (
        "asr.engine",
        "asr.model",
        "asr.cloud_model",
        "asr.api_key",
        "asr.base_url",
        "asr.device",
        "asr.diarization",
    )

    def transcriber(self) -> AsrEngine:
        # 分析任务、导出 TTS 回环验证、工具箱提取三路共享这个单例，锁保证并发首触只构建一次。
        retired: AsrEngine | None = None
        with self._lock:
            fingerprint = "|".join(
                f"{key}={self._settings.get(key, '')}" for key in self._INSTANCE_KEYS
            )
            if self._transcriber is None or fingerprint != self._fingerprint:
                # 先构建新实例：构建失败时旧实例与配置签名保持不变。
                replacement = _build_transcriber(
                    self._settings, self._models_dir, self._data_dir
                )
                retired = self._transcriber
                self._transcriber = replacement
                self._fingerprint = fingerprint
            current = self._transcriber
        if retired is not None:
            self._retire(retired)
        return current

    @staticmethod
    def _retire(engine: AsrEngine) -> None:
        close = getattr(engine, "close", None)
        if not callable(close):
            return
        try:
            close()
        except Exception:  # noqa: BLE001 - 退役失败不能阻断已生效的新实例
            _LOGGER.warning("ASR 旧实例退役失败（新实例已生效）", exc_info=True)


def wired() -> frozenset[str]:
    """代码里已有构建分支的转写引擎名，与当前机器依赖是否安装无关。"""
    return frozenset({"dashscope_cloud", "openai_compat_asr", "audiocpp"})


def supported() -> frozenset[str]:
    """当前机器真能构建出来的转写引擎名。"""
    names = set(wired())
    if importlib.util.find_spec("dashscope") is None:
        names.discard("dashscope_cloud")
    return frozenset(names)


def _resolve_diarization(
    settings: config.Settings, *, engine: str, supports: bool
) -> bool:
    """`asr.diarization` 三态：auto 按引擎能力，true 强制，其余关闭。"""
    mode = str(settings.get("asr.diarization") or "auto").strip().lower()
    if mode == "auto":
        if not supports:
            _LOGGER.info("asr.diarization=auto：%s 不支持说话人分离，本轮段不带说话人", engine)
        return supports
    wanted = config.get_bool(settings, "asr.diarization")
    if wanted and not supports:
        raise ValueError(
            f"{engine} 不支持说话人分离：请把 asr.diarization 改成 auto 或关闭"
        )
    return wanted


def _build_transcriber(
    settings: config.Settings, models_dir: Path, data_dir: Path | None = None
) -> AsrEngine:
    engine = settings.get("asr.engine", "audiocpp")
    if engine not in supported():
        available = " / ".join(sorted(supported()))
        raise ValueError(f"未知 ASR 引擎: {engine}（可用: {available}）")
    if engine == "dashscope_cloud":
        model = settings.get("asr.cloud_model", "") or _CLOUD_ASR_MODEL
        return DashscopeCloudAsrEngine(
            api_key=settings.get("asr.api_key", ""),
            model=model,
            diarization=_resolve_diarization(
                settings, engine=engine, supports=DashscopeCloudAsrEngine.supports_model(model)
            ),
        )
    if engine == "openai_compat_asr":
        _resolve_diarization(settings, engine=engine, supports=False)
        return OpenaiCompatAsrEngine(
            api_key=settings.get("asr.api_key", ""),
            model=settings.get("asr.cloud_model", ""),
            base_url=settings.get("asr.base_url", ""),
        )
    device = resolve_asr_device(settings.get("asr.device", "auto"), data_dir)
    diarize = _resolve_diarization(settings, engine=engine, supports=True)
    model_id = settings.get("asr.model", "") or "audiocpp-moss-asr"
    return AudiocppAsrEngine(
        models_dir=models_dir,
        data_dir=data_dir or models_dir.parent,
        device=device,
        diarize=diarize,
        model_id=model_id,
    )


def resolve_asr_device(requested: str | None, data_dir: Path | None = None) -> str:
    """audio.cpp 自己按二进制与显卡选后端；这里只原样透传设备意图。"""
    _ = data_dir
    return requested or "auto"


def language(settings: config.Settings) -> str:
    return settings.get("asr.language", "zh")


def separate_vocals(
    settings: config.Settings, project: dict[str, str] | None = None
) -> bool:
    """转写前是否先剥人声；默认关，项目级覆盖全局。"""
    override = (project or {}).get("asr.separate_vocals") or ""
    return str(override or settings.get("asr.separate_vocals", "0")) == "1"


_CLOUD_ENGINES = frozenset({"dashscope_cloud", "openai_compat_asr"})
_DEFAULT_ASR_MODEL = "audiocpp-moss-asr"


def missing_runtime(settings: config.Settings, data_dir: Path) -> str | None:
    """本地 audio.cpp 引擎的运行环境预检。"""
    engine = settings.get("asr.engine", "audiocpp")
    if engine in _CLOUD_ENGINES:
        return None
    from dramaclip.infra.model_manager import audio_assets

    if not audio_assets.installed(data_dir):
        return "语音运行时未安装：请先到引擎中心下载"
    return None


def missing_assets(settings: config.Settings, models_dir: Path) -> str | None:
    """当前 ASR 配置要用的本地权重是否就位；缺失返回一句人读原因。"""
    engine = settings.get("asr.engine", "audiocpp")
    if engine in _CLOUD_ENGINES:
        return None
    model_id = settings.get("asr.model", "") or _DEFAULT_ASR_MODEL
    spec = next(
        (
            item
            for item in builtin_specs()
            if item.model_id == model_id and item.engine == "audiocpp"
        ),
        None,
    )
    if spec is None:
        return f"识别模型 {model_id} 不在本地清单里，请在引擎中心重新选为生效"
    status = registry.detect_status(models_dir, spec, size="cached")
    if status["status"] != "installed":
        missing = [need.name for need in registry.missing_requires(models_dir, spec)]
        detail = f"；缺伴随模型：{'、'.join(missing)}" if missing else ""
        return (
            f"识别模型「{spec.name}」还没装齐（{spec.size_label}）{detail}——"
            "先到引擎中心下载，再开始分析"
        )
    return None
