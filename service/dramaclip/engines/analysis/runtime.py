"""引擎运行时：按设置懒构建并缓存引擎单例（模型加载昂贵，进程内只加载一次）。"""

from __future__ import annotations

import importlib.util
import logging
import threading
from pathlib import Path

from dramaclip.engines.analysis.transcriber import (
    AsrEngine,
    AudiocppAsrEngine,
    DashscopeCloudAsrEngine,
    FasterWhisperEngine,
    OpenaiCompatAsrEngine,
    ParaformerEngine,
    SenseVoiceEngine,
)
from dramaclip.infra import config, device_resolve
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

    # 实例身份键：任何一个变化都必须重建（P1-2 实锤——镜像切引擎后旧单例
    # 继续把素材送进旧引擎，云端计费与外发不受开关控制）。
    _INSTANCE_KEYS = (
        "asr.engine",
        "asr.model",
        "asr.cloud_model",
        "asr.api_key",
        "asr.base_url",
        "asr.device",
        "asr.compute_type",
        "asr.diarization",
        "asr.num_speakers",
    )

    def transcriber(self) -> AsrEngine:
        # 锁是必须的：分析任务、导出 TTS 回环验证、工具箱提取三路共享这个单例，
        # 并发首触无锁会双构建（双模型加载 + 旧实例泄漏）。
        retired: AsrEngine | None = None
        with self._lock:
            fingerprint = "|".join(
                f"{key}={self._settings.get(key, '')}" for key in self._INSTANCE_KEYS
            )
            if self._transcriber is None or fingerprint != self._fingerprint:
                # 先构建新实例：构建失败时旧实例与配置签名都保持不变，不能先把可用引擎退役。
                replacement = _build_transcriber(
                    self._settings, self._models_dir, self._data_dir
                )
                retired = self._transcriber
                self._transcriber = replacement
                self._fingerprint = fingerprint
            current = self._transcriber
        # 关闭可能等待 worker 退出，不能占着构建锁阻塞其他调用方。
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
    return frozenset(
        {
            "faster_whisper",
            "sensevoice",
            "paraformer",
            "dashscope_cloud",
            "openai_compat_asr",
            "audiocpp",
        }
    )


def supported() -> frozenset[str]:
    """当前机器真能构建出来的转写引擎名。

    ``wired()`` 回答「代码接没接」，本函数回答「这台机器现在能不能跑」；模型库的
    「引擎已接入」读前者，运行环境与调用期校验读后者。两者混用会把缺依赖的
    Paraformer 误标成储备资产，即使它已经是用户正在使用的引擎。
    """
    names = set(wired())
    # dashscope 上清单前先验包在场（v0.2.2 曾有发布包缺 dashscope 的事故）：
    # 缺包时不挂清单——选了也只会首轮转写裸 ImportError，不如如实「待接入」。
    if importlib.util.find_spec("dashscope") is None:
        names.discard("dashscope_cloud")
    try:
        import funasr  # noqa: F401
    except ImportError:
        from dramaclip.infra.model_manager import tts_runtime
        from dramaclip.infra.paths import resolve_data_dir

        if not tts_runtime.analysis_ready(resolve_data_dir()):
            names -= {"sensevoice", "paraformer"}
    return frozenset(names)


def _resolve_diarization(
    settings: config.Settings, *, engine: str, supports: bool
) -> bool:
    """`asr.diarization` 三态：auto 按引擎能力，true 强制，其余关闭。

    说话人标签决定编剧台词本里的「谁在说」和自动音色挑选找的主角，所以显式 true
    遇上做不到的引擎必须炸——静默少一层信息就是改观众所见所闻。真值集仍归
    `config.get_bool` 管，这里只多认一个 auto。
    """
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
    engine = settings.get("asr.engine", "faster_whisper")
    if engine not in supported():
        available = " / ".join(sorted(supported()))
        raise ValueError(f"未知 ASR 引擎: {engine}（可用: {available}）")
    if engine == "dashscope_cloud":
        # 云模型走专属键：asr.model 是 faster_whisper 的档位键，两者不得混写（P1-2）
        model = settings.get("asr.cloud_model", "") or _CLOUD_ASR_MODEL
        return DashscopeCloudAsrEngine(
            api_key=settings.get("asr.api_key", ""),
            model=model,
            diarization=_resolve_diarization(
                settings, engine=engine, supports=DashscopeCloudAsrEngine.supports_model(model)
            ),
        )
    if engine == "openai_compat_asr":
        # 标准端点没有统一的说话人字段：auto 关、false 关，显式 true 在核验里炸
        _resolve_diarization(settings, engine=engine, supports=False)
        return OpenaiCompatAsrEngine(
            api_key=settings.get("asr.api_key", ""),
            model=settings.get("asr.cloud_model", ""),
            base_url=settings.get("asr.base_url", ""),
        )
    device = resolve_asr_device(engine, settings.get("asr.device", "auto"), data_dir)
    if engine == "audiocpp":
        diarize = _resolve_diarization(settings, engine=engine, supports=True)
        return AudiocppAsrEngine(
            models_dir=models_dir,
            data_dir=data_dir or models_dir.parent,
            device=device,
            diarize=diarize,
        )
    if engine == "paraformer":
        diarize = _resolve_diarization(
            settings, engine=engine, supports=ParaformerEngine.supports_diarization
        )
        return ParaformerEngine(
            models_dir=models_dir,
            vad_model_dir=models_dir / "asr" / "fsmn-vad" if diarize else None,
            spk_model_dir=models_dir / "asr" / "campplus" if diarize else None,
            num_speakers=config.get_int(settings, "asr.num_speakers"),
            device=device,
        )
    # 剩下两个引擎没有说话人通道：auto 关、false 关，显式 true 在核验里炸
    _resolve_diarization(settings, engine=engine, supports=False)
    if engine == "sensevoice":
        return SenseVoiceEngine(models_dir=models_dir, device=device)
    model_size = settings.get("asr.model", "base")
    return FasterWhisperEngine(
        model_size,
        device=device,
        models_dir=models_dir / "asr" / "faster-whisper",
        compute_type=settings.get("asr.compute_type", "auto"),
    )


def resolve_asr_device(engine: str, requested: str | None, data_dir: Path | None) -> str:
    """设备解析的唯一入口是 `device_resolve`；这里只决定「有没有解析入口」。

    `data_dir is None` 原样透传意图：`resolve_data_dir()` 会 mkdir，不该藏在引擎构造里
    （测试会因此往真实用户目录写）。自检（`selftest._build_asr`）调同一个函数，判据
    只有这一份。`compute_type` 不在解析范围——它是 ctranslate2 的量化档位
    （int8/float16），CPU 上同样有意义。
    """
    if data_dir is None:
        return requested or "auto"
    resolution = device_resolve.resolve_engine("asr", engine, requested, data_dir)
    return resolution.device if resolution is not None else (requested or "auto")


def language(settings: config.Settings) -> str:
    return settings.get("asr.language", "zh")


def separate_vocals(
    settings: config.Settings, project: dict[str, str] | None = None
) -> bool:
    """转写前是否先剥人声（0.2.8 S 线）。

    默认关；**项目级覆盖全局**——同一台机器上，一部 BGM 压得重的剧开、一部对白干
    净的剧关，是常态（热词同款裁决，2026-11-12）。空值视为「没意见」，回落全局。
    """
    override = (project or {}).get("asr.separate_vocals") or ""
    return str(override or settings.get("asr.separate_vocals", "0")) == "1"


#: 云端引擎没有本地权重：预检放行，缺 Key/网络由调用期按既有分档报错。
_CLOUD_ENGINES = frozenset({"dashscope_cloud", "openai_compat_asr"})

#: 本地引擎 → 需要的资产清单（模型 id，与 builtin_specs 同键）。
_LOCAL_ASSETS = {
    "sensevoice": ("sensevoice-small",),
    "paraformer": ("paraformer-large",),
    "audiocpp": ("audiocpp-moss-asr",),
}


def _funasr_available() -> bool:
    """主进程能否直接 import funasr；打包态主包刻意不含它。"""
    try:
        return importlib.util.find_spec("funasr") is not None
    except (ImportError, ValueError):
        return False


def missing_runtime(settings: config.Settings, data_dir: Path) -> str | None:
    """本地 funasr 引擎的运行环境预检：缺组时在投递前挡住，不逐集刷失败。"""
    engine = settings.get("asr.engine", "faster_whisper")
    if engine == "audiocpp":
        from dramaclip.infra.model_manager import audio_assets

        if not audio_assets.installed(data_dir):
            return "audio.cpp 运行时未安装：先到引擎中心下载语音运行时"
        return None
    if engine not in _LOCAL_ASSETS or _funasr_available():
        return None
    from dramaclip.infra import runtime_copy
    from dramaclip.infra.model_manager import tts_runtime

    state = tts_runtime.status(data_dir)
    if (state.get("groups") or {}).get("funasr"):
        return None
    return runtime_copy.missing_runtime(
        "本地转写",
        where=runtime_copy.WHERE_ASR,
        detail="本地 ASR 依赖组未安装或导入失败（funasr）",
        venv_python=tts_runtime.venv_python(data_dir),
    )


def missing_assets(settings: config.Settings, models_dir: Path) -> str | None:
    """当前 ASR 配置要用的本地权重是否就位；缺失返回一句人读原因（带下载入口）。

    为什么要有这一层：新用户第一次扫集时默认识别模型还没下载，整场分析会按集
    逐条失败，任务中心刷出一屏红字——失败原因虽然写着「去引擎中心下载」，但
    用户看到的是 8 条失败而不是 1 条待办。这里把判据前移到投递前，只查「本地
    权重在不在」这一件事；设备/CUDA 运行库仍由引擎构建期自己报（多判一层就是
    第二份判据，两边迟早说不一样的话）。
    """
    engine = settings.get("asr.engine", "faster_whisper")
    if engine in _CLOUD_ENGINES:
        return None
    if engine == "faster_whisper":
        size = settings.get("asr.model", "base")
        wanted: tuple[str, ...] = (f"faster-whisper-{size}",)
    else:
        wanted = _LOCAL_ASSETS.get(engine, ())
    if not wanted:
        return None
    specs = {spec.model_id: spec for spec in builtin_specs()}
    for model_id in wanted:
        spec = specs.get(model_id)
        if spec is None:
            continue
        # size="cached"：只读进程内体积缓存，装没装每次实算——预检不能被
        # 多 GB 目录的逐文件求和拖成秒级阻塞。
        status = registry.detect_status(models_dir, spec, size="cached")
        if status["status"] != "installed":
            return (
                f"识别模型「{spec.name}」还没下载（{spec.size_label}）——"
                "先到引擎中心下载，再开始分析"
            )
    return None
