"""analysis 源签名与语义 stamp 判据（P3 第一刀）。

从 `flows/analysis_job.py` 抽出：这组函数只回答“源变没变、语义配置变没变”，
不碰任务状态、不跑模型、不写库。任务编排仍留在 `analysis_job.py`。

打桩入口随之收敛到本模块：测试要模拟 OCR 通道可用/不可用，直接 patch
`analysis_signatures._ocr_channel_available`，不再需要同时改两个模块。
`analysis_job` 仍重导出签名函数，旧导入路径保持可用。
"""

from __future__ import annotations

import hashlib
import importlib
from pathlib import Path
from typing import Any

from dramaclip.context import AppContext
from dramaclip.engines.analysis import pipeline


def _ocr_channel_available(context: AppContext) -> bool:
    """OCR 字幕通道是否可用：设置开关开启 + rapidocr（ml extras）已安装。

    可用性参与源签名：通道缺失时产物是纯 ASR 降级版，依赖装好后签名失配即强制重算，
    降级结果不会在「条件已修复」后永久滞留。
    """
    if context.settings.get("analysis.ocr_enabled", "1") != "1":
        return False
    try:
        importlib.import_module("rapidocr")
    except ImportError:
        return False
    return True


def _llm_stamp(settings: dict[str, str]) -> str:
    """语义层配置签名（模型+提示词当前值的摘要）——换配置后签名失配，语义自动重跑。

    提示词取 llm_prompts 注册表而非裸 settings 键（settings 扫描器会报
    未登记读键）：注册表的 default/override 就是语义层实际吃到的文本。
    """
    from dramaclip.engines import llm_prompts

    def _prompt_text(key: str) -> str:
        spec = llm_prompts.SPEC_BY_KEY.get(key)
        if spec is None:
            return ""
        override = str(settings.get(key, "")).strip()
        return override if override and override != spec.default else spec.default

    basis = "|".join(
        [
            str(settings.get("llm.model", "")),
            _prompt_text("prompt.conflict_system"),
            _prompt_text("prompt.genre_system"),
        ]
    )
    return hashlib.md5(basis.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]


def _vision_model_identity(settings: dict[str, str]) -> str:
    """画面模型身份；不把 API Key 写进签名，只区分云端端点/模型与本地模型。"""
    if str(settings.get("vision.cloud", "")).strip() == "1":
        base_url = str(settings.get("vision.cloud_base_url", "")).strip().rstrip("/")
        model = str(settings.get("vision.cloud_model", "")).strip()
        return f"cloud:{base_url}|{model}"
    model = str(settings.get("vision.model", "")).strip()
    return f"local:{model}"


def _vision_stamp(settings: dict[str, str]) -> str:
    """画面理解配置签名段：采样档位或实际模型变化后，旧 frames 按新配置补跑。

    档位到 (帧数×帧宽) 的映射单源在 engines.vision.runtime；模型身份额外哈希，
    避免把端点密钥/完整 URL 明文写进剧集签名。
    """
    from dramaclip.engines.vision import runtime as vision_engine

    quality = vision_engine.quality_stamp(settings)
    if quality == "off":
        return quality
    identity = _vision_model_identity(settings)
    digest = hashlib.md5(identity.encode("utf-8"), usedforsecurity=False).hexdigest()[:8]
    return f"{quality}-{digest}"


def _stored_stamp_part(episode: dict[str, Any], index: int, fallback: str) -> str:
    """库内签名的第 index 段 stamp（越界/旧库缺段时回 fallback）。"""
    parts = str(episode.get("source_signature") or "").split("|")
    return parts[index] if len(parts) > index else fallback


def _current_signature(context: AppContext, episode: dict[str, Any]) -> str | None:
    base = _raw_signature(context, episode)
    if base is None:
        return None
    # 语义 stamp 与画面 stamp 拼尾：源签名相同时，LLM 配置变化让语义列（冲突分/
    # 高光/题材）按新配置重跑，画面理解档位变化让 frames 按新档位补跑——
    # 转写/OCR/场景两样都不陪跑（它们只跟源走）。
    return f"{base}|{_llm_stamp(context.settings)}|{_vision_stamp(context.settings)}"


def _raw_signature(context: AppContext, episode: dict[str, Any]) -> str | None:
    """源签名（不含语义 stamp）：转写/OCR/场景/音频属于源，不随语义配置变。"""
    return pipeline.source_signature(
        Path(str(episode["source_path"])),
        ocr_channel=_ocr_channel_available(context),
    )


def _stored_raw_part(episode: dict[str, Any]) -> str:
    """库内签名的源段（语义 stamp 上线前的旧库整串就是源段）。"""
    return str(episode.get("source_signature") or "").split("|")[0]


def _raw_matches(episode: dict[str, Any], raw_signature: str | None) -> bool:
    """库内签名的源段 == 当前源签名（语义 stamp 不参与）。"""
    return bool(raw_signature) and _stored_raw_part(episode) == raw_signature


def _source_stale(context: AppContext, episode: dict[str, Any]) -> bool:
    """源文件变了（或旧库 NULL 签名）→ 第一层产物不可信，需重算（B8）。

    只看源段：语义 stamp 变化（换 LLM 模型/语义提示词）不算源失效——那是
    `_semantic_stale`，重跑语义层即可，转写/OCR/场景不必陪跑。
    源文件不可读时返回 False：缺文件的失败交给分析引擎自己报错留痕，不做签名失效。
    """
    base = _raw_signature(context, episode)
    if base is None:
        return False
    return _stored_raw_part(episode) != base


def _semantic_stale(context: AppContext, episode: dict[str, Any]) -> bool:
    """换 LLM 模型/语义提示词而源未变 → 语义列需按新配置重跑（第一层保留）。

    旧库无 stamp 段（stamp 上线前的存量）也判 stale：语义层按当前配置补跑一次。
    只比 LLM 段：画面档位变化是 `_vision_stale` 的事，不该让语义层陪跑。
    """
    base = _raw_signature(context, episode)
    if base is None or _stored_raw_part(episode) != base:
        return False
    stored = str(episode.get("source_signature") or "")
    return "|" not in stored or _stored_stamp_part(episode, 1, "") != _llm_stamp(
        context.settings
    )


def _vision_stale(context: AppContext, episode: dict[str, Any]) -> bool:
    """画面理解档位变更而源未变 → 旧 frames 按新档位补跑（转写/OCR/场景不陪跑）。

    旧库无画面段（两段式签名的存量）不判 stale：那些 frames 产自默认完整档，
    只有显式存过画面段且与当前档位不符才补跑——升级不触发全库画面理解重算。
    """
    base = _raw_signature(context, episode)
    if base is None or _stored_raw_part(episode) != base:
        return False
    stored = str(episode.get("source_signature") or "")
    if len(stored.split("|")) < 3:
        return False
    return _stored_stamp_part(episode, 2, "") != _vision_stamp(context.settings)
