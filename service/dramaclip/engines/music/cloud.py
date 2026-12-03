"""百炼 Fun-Music 云端 BGM 引擎（纯器乐）。

与本地 ACE-Step 的 duck protocol 对齐：is_available / synthesize。Fun-Music
是邀测模型，服务端点是 Workspace 级 MaaS 地址；配置里的 base_url 可填完整
生成端点，也可只填到 /api/v1（自动补全）。请求非流式，拿 audio.url 或
audio.data，落成 mp3 后交给 bgm.api 统一转码入库。

不在此处做「连通性测试」：真测就是生成一首并计费，零成本探针不存在。
"""

from __future__ import annotations

import base64
import json
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from dramaclip.engines.music.generator import GenerateRequest

_DEFAULT_ENDPOINT = "https://dashscope.aliyuncs.com/api/v1/services/audio/music/generation"
_ENDPOINT_SUFFIX = "/services/audio/music/generation"
_MAX_AUDIO_BYTES = 100 * 1024 * 1024
_DOWNLOAD_CHUNK_BYTES = 64 * 1024


def _validate_http_url(raw: str) -> None:
    """云端端点与音频 URL 只允许 HTTP(S)，拒绝本地文件和 URL 内嵌凭据。"""
    parsed = urlsplit(raw)
    if parsed.scheme not in {"http", "https"} or parsed.netloc == "":
        raise ValueError("云端配乐地址必须是完整的 http:// 或 https:// 地址")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("云端配乐地址不能内嵌用户名或密码，请使用 API Key 字段")


def resolve_endpoint(base_url: str) -> str:
    """配置地址 → 生成端点。

    支持三种写法：空（官方默认）、到 /api/v1、完整生成端点。只填
    Workspace 根地址时补 /api/v1/services/audio/music/generation。
    """
    base = base_url.strip().rstrip("/")
    if base == "":
        return _DEFAULT_ENDPOINT
    _validate_http_url(base)
    if base.endswith(_ENDPOINT_SUFFIX):
        return base
    if base.endswith("/api/v1"):
        return f"{base}{_ENDPOINT_SUFFIX}"
    return f"{base}/api/v1{_ENDPOINT_SUFFIX}"


class FunMusicEngine:
    """Fun-Music 单曲生成（duck protocol：is_available/synthesize）。"""

    is_cloud = True

    def __init__(self, api_key: str, model: str = "fun-music-v1", base_url: str = "") -> None:
        self._api_key = api_key.strip()
        self._model = model.strip() or "fun-music-v1"
        self._base_url = base_url.strip()

    @property
    def name(self) -> str:
        return "funmusic"

    def _safe_detail(self, detail: str) -> str:
        """服务商错误体可能回显 Authorization，离开引擎前替换本密钥。"""
        if not detail:
            return ""
        return detail.replace(self._api_key, "[REDACTED]") if self._api_key else detail

    def is_available(self) -> tuple[bool, str]:
        if self._api_key == "":
            return False, "云端配乐需要 API Key：请启用一条含密钥的云端配置"
        if self._model == "":
            return False, "云端配乐缺少模型名"
        return True, "云端模型就绪"

    def synthesize(self, request: GenerateRequest, out_dir: Path) -> Path:
        available, reason = self.is_available()
        if not available:
            raise RuntimeError(reason)
        out_dir.mkdir(parents=True, exist_ok=True)
        payload = {
            "model": self._model,
            "input": {
                "prompt": request.caption.strip() or "Cinematic instrumental background music",
                # BGM 床必须无人声；Fun-Music 的纯音乐开关优先级高于 lyrics/gender
                "is_instrumental": True,
            },
            "format": "mp3",
        }
        endpoint = resolve_endpoint(self._base_url)
        req = urllib.request.Request(
            endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self._api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=300) as response:  # noqa: S310 - 配置端点
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                f"云端配乐请求失败（HTTP {exc.code}）：{self._safe_detail(detail)}"
            ) from exc
        except urllib.error.URLError as exc:
            raise RuntimeError(f"云端配乐连接失败：{exc.reason}") from exc
        except json.JSONDecodeError as exc:
            raise RuntimeError("云端配乐返回不是合法 JSON") from exc

        audio = self._audio_of(body)
        if audio is None:
            raise RuntimeError(f"云端配乐没有返回音频：{self._safe_detail(str(body))[:300]}")
        dest = out_dir / f"funmusic-{uuid.uuid4().hex}.mp3"
        data = audio.get("data")
        if isinstance(data, str) and data.strip() != "":
            if len(data) > (_MAX_AUDIO_BYTES * 4 // 3) + 4:
                raise RuntimeError("云端配乐返回的 base64 音频超过大小上限")
            try:
                dest.write_bytes(base64.b64decode(data, validate=True))
            except ValueError as exc:
                dest.unlink(missing_ok=True)
                raise RuntimeError("云端配乐返回的 base64 音频无法解码") from exc
        else:
            url = audio.get("url")
            if not isinstance(url, str) or url.strip() == "":
                raise RuntimeError("云端配乐没有返回 audio.url 或 audio.data")
            self._download(url.strip(), dest)
        if not dest.is_file() or dest.stat().st_size == 0:
            raise RuntimeError("云端配乐下载后音频为空")
        return dest

    @staticmethod
    def _audio_of(body: dict[str, Any]) -> dict[str, Any] | None:
        output = body.get("output")
        if not isinstance(output, dict):
            return None
        audio = output.get("audio")
        if isinstance(audio, dict):
            return audio
        # 兼容少数把 audio 放在 output.output 里的返回
        inner = output.get("output")
        if isinstance(inner, dict):
            nested_audio = inner.get("audio")
            if isinstance(nested_audio, dict):
                return nested_audio
        return None

    @staticmethod
    def _download(url: str, dest: Path) -> None:
        _validate_http_url(url)
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=300) as response:  # noqa: S310 - 服务端返回的音频 URL
                total = 0
                with dest.open("wb") as handle:
                    while True:
                        chunk = response.read(_DOWNLOAD_CHUNK_BYTES)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > _MAX_AUDIO_BYTES:
                            raise RuntimeError("云端配乐音频下载超过大小上限")
                        handle.write(chunk)
        except urllib.error.HTTPError as exc:
            dest.unlink(missing_ok=True)
            raise RuntimeError(f"云端配乐音频下载失败（HTTP {exc.code}）") from exc
        except urllib.error.URLError as exc:
            dest.unlink(missing_ok=True)
            raise RuntimeError(f"云端配乐音频下载失败：{exc.reason}") from exc
        except Exception:
            dest.unlink(missing_ok=True)
            raise
