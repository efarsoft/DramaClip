"""OpenAI 兼容端点的语音合成（/v1/audio/speech）：一个适配器吃所有兼容服务商。

广度面的通用适配器（业主拍板「备胎+扩容：加模型=加预设行」）：SiliconFlow
（CosyVoice2 / fishaudio / GPT-SoVITS / MOSS-TTSD）、OpenAI 官方及未来任何挂
``/v1/audio/speech`` 的服务商，改 base_url+model+voice 即接入——不再逐家写
适配器。质量面仍归各家原生适配器：百炼 CosyVoice 的音色表/情感控制、克隆参
考音频直传都不在 OpenAI 兼容合同里，那些诉求走 cosyvoice_cloud。

voice 传法跟服务商走：SiliconFlow 系统音色=「模型名:音色」（如
``FunAudioLLM/CosyVoice2-0.5B:alex``），克隆音色=``speech:`` uri；OpenAI 官方
则是短音色名。未配音色且模型名含「/」（SiliconFlow 命名法）时回落
``{model}:alex`` 官方示范音色，其余情况如实报缺——兼容合同没有统一默认音色
体系，猜一个等于把失败推迟到合成期。
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from dramaclip.engines.tts.base import EngineCaps
from dramaclip.infra import compute
from dramaclip.infra.cloud_governor import CloudPolicy, governor_for
from dramaclip.infra.openai_http import auth_headers, json_body, mask_key, read_error_body

_LOGGER = logging.getLogger(__name__)

# SiliconFlow 官方文档的示范音色：系统音色必须带模型前缀，8 音色里取男声标杆
_FALLBACK_VOICE_TAIL = "alex"

# 合成是可能已计费的非幂等 POST：只给限流/5xx/连接抖动一次额外尝试；超时不证明
# 未计费，因此不像无副作用查询那样默认重试到 3 次。
_TTS_POLICY = CloudPolicy(
    max_attempts=2,
    network_backoff=(5.0,),
    rate_backoff=(10.0,),
    server_backoff=(5.0,),
)


class OpenaiCompatTtsEngine:
    """通用兼容端点合成：标准库 HTTP 直连，响应即音频字节。"""

    def __init__(self, api_key: str, model: str, base_url: str) -> None:
        key = api_key.strip()
        if key == "":
            raise ValueError(
                "兼容端点 TTS 需要 API Key：引擎中心 → 配音 TTS → 云端配置，"
                "选中兼容端点配置点「使用中」（或编辑配置保存密钥）；"
                "已配置过仍报错时，重启服务即可自动同步"
            )
        if base_url.strip() == "":
            raise ValueError(
                "兼容端点 TTS 需要接口地址：引擎中心 → 配音 TTS → 云端配置，"
                "编辑该配置填入服务商的 base_url（如 https://api.siliconflow.cn/v1）"
            )
        self._api_key = key
        self._model = model.strip()
        self._base_url = base_url.strip().rstrip("/")
        self._governor = governor_for(
            "tts",
            "openai_compat",
            self._model,
            base_url=self._base_url,
            policy=_TTS_POLICY,
        )

    @property
    def name(self) -> str:
        return f"openai_compat:{self._model}"

    def capabilities(self) -> EngineCaps:
        return EngineCaps(
            # response_format=wav 不传 sample_rate，服务商默认 44100
            sample_rate=44100,
            supports_cloning=True,  # voice 传服务商克隆 uri 即用（SiliconFlow speech: 系）
            supports_emotion=False,  # 情感控制不在兼容合同里
            speed_control="none",
            available=True,  # 构造成功即视为可用（Key/地址在构造期已校验）
            reason="云端可达（兼容端点，按服务商计费）",
        )

    def is_available(self) -> tuple[bool, str]:
        return True, "云端可达（兼容端点，按服务商计费）"

    def compute(self) -> compute.ComputeReport:
        return compute.cloud("tts.openai_compat")

    def _voice(self, voice: str) -> str:
        voice = voice.strip()
        if voice != "":
            return voice
        if "/" in self._model:
            return f"{self._model}:{_FALLBACK_VOICE_TAIL}"
        raise ValueError(
            "兼容端点 TTS 需要音色：按服务商格式填写（SiliconFlow=模型名:音色名，"
            "OpenAI=短音色名，克隆音色填 speech: uri）——配音 TTS 生效卡可选或自定义"
        )

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:
        import urllib.error
        import urllib.request

        payload = {
            "model": self._model,
            "input": text,
            "voice": self._voice(voice),
            # wav 走 44100 默认采样率：pydub 直读，与本地链的响度归一无缝衔接
            "response_format": "wav",
            "speed": 1.0,
            "gain": 0.0,
        }
        request = urllib.request.Request(
            f"{self._base_url}/audio/speech",
            data=json_body(payload),
            headers=auth_headers(self._api_key),
        )
        def _fetch() -> bytes:
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    return bytes(response.read())
            except urllib.error.HTTPError as exc:
                detail = mask_key(read_error_body(exc, limit=200), self._api_key)
                raise RuntimeError(f"HTTP {exc.code}: {detail}") from exc

        def _on_retry(decision: Any, exc: BaseException) -> None:
            _LOGGER.warning(
                "OpenAI 兼容 TTS 调用失败（%s），%.1fs 后重试：%s",
                decision.reason,
                decision.delay_s,
                exc,
            )

        audio = self._governor.execute(_fetch, on_retry=_on_retry)
        if not audio:
            raise RuntimeError("响应为空——服务商没有返回音频字节")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(audio)
        return out_path
