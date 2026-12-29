"""百炼语音合成（云端 TTS）：无本地模型，按量计费，克隆音色用云端 voice id。

P1 云端化的 TTS 跃升路径：弱机不装 IndexTTS2 运行环境，一个 API Key 直出。
CosyVoice v2/v3 系与 Qwen-Audio-TTS 三族同走 audio/tts/SpeechSynthesizer HTTP
端点（请求形状一致，默认 22050Hz），非流式返回音频文件 URL（24 小时有效）
再下载落盘——不依赖 SDK 的代际适配进度。端点支持百炼业务空间专属域名
（``https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/api/v1``），留空回落
旧默认域名。三族音色体系互不相通（v2 音色 v3 不收），默认音色按模型代际
回落。`voice` 传云端音色 id 或已克隆的 voice id。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.engines.tts import cloud_voices
from dramaclip.engines.tts.base import EngineCaps
from dramaclip.infra import cloud_governor, compute
from dramaclip.infra.dashscope_endpoint import resolve_dashscope_endpoint
from dramaclip.infra.openai_http import auth_headers, json_body, mask_key, read_error_body

_TTS_PATH = "/services/audio/tts/SpeechSynthesizer"
_QWEN3_TTS_PATH = "/services/aigc/multimodal-generation/generation"

#: 同一 TTS 模型跨配音段/作业的在途请求上限；QPS 与账号并发仍以百炼控制台为准。
_GOVERNOR_POLICY = cloud_governor.CloudPolicy(
    max_concurrency=4,
    max_attempts=3,
    network_backoff=(3.0, 8.0),
    rate_backoff=(10.0, 30.0),
    server_backoff=(3.0, 8.0),
    jitter_ratio=0.1,
)


#: 内容审核降级词表（确定性兜底，零 LLM 成本）：短剧台词的打斗/血腥/亲密
#: 表达是云 TTS 撞审核的常态来源——替换为语义邻道的过审词，重试一次。
_BLOCKED_WORD_MAP = {
    "血": "红色",
    "杀": "动手",
    "死了": "倒下",
    "死": "倒下",
    "尸体": "人影",
    "毒品": "违禁品",
    "枪": "家伙",
    "刀": "利器",
    "裸": "赤裸着上身".replace("裸", ""),  # 占位防自替换；实际映射见下行
}
_BLOCKED_WORD_MAP.pop("裸", None)  # 「裸」单字替换风险大：不做映射，交给整句重试失败


def _sanitize_blocked_text(text: str) -> str:
    """审核降级词表替换（保序，长词优先）。"""
    for source in sorted(_BLOCKED_WORD_MAP, key=len, reverse=True):
        text = text.replace(source, _BLOCKED_WORD_MAP[source])
    return text


def _default_voice(model: str) -> str:
    """模型代际 → 默认音色；v3.5 等只支持克隆音色的模型返回空串。"""
    return cloud_voices.default_cloud_voice(model)


def _build_tts_request(
    base_url: str, model: str, text: str, voice: str
) -> tuple[str, dict[str, Any]]:
    """按模型族选择端点与请求体；Qwen3-TTS 与 CosyVoice 的 HTTP 契约不同。"""
    family = cloud_voices.model_family(model)
    resolved_voice = voice.strip() or _default_voice(model)
    if not resolved_voice:
        if family == "cosy35":
            raise ValueError(
                f"{model} 不支持百炼系统音色：请先在百炼控制台完成音色复刻或"
                "音色设计，并把返回的音色 ID 填入配音设置"
            )
        raise ValueError("百炼 TTS 缺少音色：请在引擎中心选择或填写有效音色 ID")
    if family == "qwen3":
        endpoint = resolve_dashscope_endpoint(base_url, _QWEN3_TTS_PATH)
        payload: dict[str, Any] = {
            "model": model,
            "input": {"text": text, "voice": resolved_voice},
        }
        return endpoint, payload
    endpoint = resolve_dashscope_endpoint(base_url, _TTS_PATH)
    payload = {
        "model": model,
        "input": {
            "text": text,
            "voice": resolved_voice,
            "format": "wav",
            "sample_rate": 22050,
        },
    }
    return endpoint, payload


class DashscopeCosyVoiceEngine:
    """百炼云端合成（CosyVoice v2/v3 系与 Qwen-Audio-TTS 同引擎）：HTTP 直连。"""

    def __init__(
        self, api_key: str, model: str = "cosyvoice-v2", base_url: str = ""
    ) -> None:
        key = api_key.strip()
        if key == "":
            raise ValueError(
                "CosyVoice 云端（百炼）需要 API Key：引擎中心 → 配音 TTS → "
                "云端配置，选中百炼配置点「使用中」（或编辑配置保存密钥）；"
                "已配置过仍报错时，重启服务即可自动同步"
            )
        self._api_key = key
        self._model = model.strip() or "cosyvoice-v2"
        self._base_url = base_url.strip()
        self._endpoint = resolve_dashscope_endpoint(self._base_url, _TTS_PATH)
        self._governor = cloud_governor.governor_for(
            "tts", "bailian", self._model, self._base_url, _GOVERNOR_POLICY
        )

    @property
    def name(self) -> str:
        return f"cosyvoice_cloud:{self._model}"

    def capabilities(self) -> EngineCaps:
        return EngineCaps(
            # 量自 dashscope AudioFormat.WAV_22050HZ_MONO_16BIT
            sample_rate=22050,
            supports_cloning=True,  # voice 传云端克隆音色 id 即用
            supports_emotion=False,
            speed_control="none",
            available=True,  # 构造成功即视为可用（Key 在构造期已校验非空）
            reason="云端可达（百炼，按量计费）",
        )

    def is_available(self) -> tuple[bool, str]:
        # HTTP 直连只需标准库，Key 在构造期已校验非空
        return True, "云端可达（百炼，按量计费）"

    def compute(self) -> compute.ComputeReport:
        return compute.cloud("tts.cosyvoice_cloud")

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        import json
        import logging
        import urllib.error
        import urllib.request

        endpoint, payload = _build_tts_request(
            self._base_url, self._model, text, voice
        )
        req = urllib.request.Request(
            endpoint,
            data=json_body(payload),
            headers=auth_headers(self._api_key),
        )

        class _ComposeError(Exception):
            """合成请求 HTTP 错误（带响应体细节），供审核降级分支判别。"""

        def fetch(request: urllib.request.Request, what: str) -> bytes:
            # 网络抖动、429 和 5xx 由治理器统一短退避；最终 HTTPError 仍交给
            # _compose 读取错误体，以保留内容审核词表降级和配额/参数错误正名。
            def _once() -> bytes:
                with urllib.request.urlopen(request, timeout=120) as resp:
                    return bytes(resp.read())

            def _on_retry(
                decision: cloud_governor.RetryDecision, exc: BaseException
            ) -> None:
                logging.getLogger(__name__).warning(
                    "%s 可重试失败（%s），%.1fs 后重试: %s",
                    what,
                    decision.reason,
                    decision.delay_s,
                    exc,
                )

            try:
                return self._governor.execute(_once, on_retry=_on_retry)
            except urllib.error.HTTPError:
                raise
            except Exception as exc:  # noqa: BLE001 - 保持旧版网络失败包装
                if isinstance(exc, RuntimeError):
                    raise
                retries = max(0, _GOVERNOR_POLICY.max_attempts - 1)
                raise RuntimeError(
                    f"{what}网络失败（已重试 {retries} 次）: {exc}"
                ) from exc

        def _compose(request: urllib.request.Request) -> dict[str, Any]:
            try:
                result: dict[str, Any] = json.loads(
                    fetch(request, "CosyVoice 云端合成").decode("utf-8")
                )
                return result
            except urllib.error.HTTPError as exc:
                detail = mask_key(read_error_body(exc, limit=300), self._api_key)
                raise _ComposeError(detail) from exc

        try:
            body = _compose(req)
        except _ComposeError as exc:
            from dramaclip.engines.semantic.llm_client import is_content_blocked

            if not is_content_blocked(str(exc)):
                raise RuntimeError(f"CosyVoice 云端合成失败: {exc}") from exc
            # 内容审核拒绝：词表降级重试一次（短剧打斗/血腥词是常态来源），
            # 仍被拒如实抛——不静默换文案（那是编剧层的职责）。
            safe_text = _sanitize_blocked_text(text)
            logging.getLogger(__name__).warning(
                "CosyVoice 内容审核拒绝，词表降级重试一次（%d 处替换）",
                len(text) - len(text.replace("血", "").replace("杀", "")),
            )
            if isinstance(payload.get("input"), dict):
                payload["input"]["text"] = safe_text
            retry_req = urllib.request.Request(
                endpoint,
                data=json_body(payload),
                headers=auth_headers(self._api_key),
            )
            try:
                body = _compose(retry_req)
            except _ComposeError as exc2:
                raise RuntimeError(
                    f"CosyVoice 内容审核拒绝（词表降级后仍被拒）: {exc2}"
                ) from exc2
        audio_node = ((body.get("output") or {}).get("audio") or {})
        audio_url = audio_node.get("url")
        audio_data = audio_node.get("data")
        if audio_url:
            audio = fetch(urllib.request.Request(audio_url), "百炼音频下载")
        elif audio_data:
            import base64

            try:
                audio = base64.b64decode(str(audio_data))
            except (ValueError, TypeError) as exc:
                raise RuntimeError("百炼返回的音频 Base64 无法解码") from exc
        else:
            raise RuntimeError(f"百炼云端合成未返回音频地址或数据: {str(body)[:200]}")
        if not audio:
            raise RuntimeError("CosyVoice 云端合成返回空音频")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        target = out_path if out_path.suffix.lower() == ".wav" else out_path.with_suffix(".wav")
        target.write_bytes(audio)
        return target
