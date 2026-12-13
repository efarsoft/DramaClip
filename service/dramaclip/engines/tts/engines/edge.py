"""Edge TTS 引擎：微软云端免费合成，无需本地模型（依赖准入：edge-tts，纯 Python）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import logging
import socket
from pathlib import Path
from typing import Any

from dramaclip.engines.tts.base import DEFAULT_VOICE, EngineCaps, audio_duration_s
from dramaclip.engines.tts.text_split import split_long_text
from dramaclip.infra import compute

SYNTH_TIMEOUT_S = 45.0

#: 长文本切块上限（text_split 对 CJK 文本自动用 200，latin 用 500）。
#: edge 服务端对超长单请求会自行再切且易触发 45s 超时，客户端先切更稳。
#: 分块 mp3 直接按字节序拼接：各块同格式（audio-24khz-48kbitrate-mono-mp3，
#: CBR 无帧头依赖），播放器按流解码，块边界无爆音；实测口径见 text_split 注释。
_CLOUD_HOST = ("speech.platform.bing.com", 443)
_CLOUD_PROBE_TIMEOUT_S = 5.0


def _cloud_reachable() -> bool:
    """TCP 连通性探测：只测到云端合成服务的握手，不发合成请求（不花钱不触内容审核）。"""
    try:
        with socket.create_connection(_CLOUD_HOST, timeout=_CLOUD_PROBE_TIMEOUT_S):
            return True
    except OSError:
        return False


def _cues_path(audio_path: Path) -> Path:
    """词界 cue sidecar 约定路径（与 synthesis._cues_sidecar 同一约定）。"""
    return audio_path.with_name(audio_path.stem + ".cues.json")


def _assert_edge_voice(voice: str) -> str:
    """非 Edge 音色名（如旧库残留的 Kokoro 名）**报错不换声**：静默改用
    DEFAULT_VOICE 就是「挑了一张卡、听的是另一把嗓子」，查起来比失败难十倍。
    旧残留值应由音色库回填成一张卡再选。"""
    if voice.startswith("zh-"):
        return voice
    raise ValueError(
        f"Edge 没有音色「{voice or '未指定'}」——不静默改用 {DEFAULT_VOICE}，"
        "请换一个 zh- 开头的音色，或在音色库里选一张卡"
    )


def _write_cues(audio_path: Path, cues: list[dict[str, Any]]) -> None:
    """词界边车落盘。它是增强产物：写失败不影响音频，只留一条调试日志。"""
    try:
        _cues_path(audio_path).write_text(
            json.dumps(cues, ensure_ascii=False), encoding="utf-8"
        )
    except OSError as exc:
        logging.getLogger(__name__).debug("词界边车写入失败（忽略）: %s", exc)


def _communicate(text: str, voice: str) -> Any:
    """合成请求：显式要词界事件。

    库默认只给句边界，而解说字幕的真实词时取自 WordBoundary——不显式要，
    `.cues.json` 永远不会落下，字幕一直是按字数比例估的。
    """
    import edge_tts  # 可选依赖懒加载

    return edge_tts.Communicate(text, voice, boundary="WordBoundary")


class EdgeTtsTimeout(TimeoutError):
    """edge-tts 合成超时（网络不佳/服务不可达）。"""


class EdgeTtsEngine:
    @property
    def name(self) -> str:
        return "edge"

    def capabilities(self) -> EngineCaps:
        available, reason = self.is_available()
        return EngineCaps(
            # 量自 edge_tts/communicate.py：outputFormat=audio-24khz-48kbitrate-mono-mp3
            sample_rate=24000,
            supports_cloning=False,  # 固定音色库，无参考音频入口
            supports_emotion=False,  # 音色自带风格，请求级情绪参数未开放
            # 量自 Communicate.__init__ 签名：rate: str = '+0%'（如 '+20%'）
            speed_control="native",
            available=available,
            reason=reason,
        )

    def is_available(self) -> tuple[bool, str]:
        if importlib.util.find_spec("edge_tts") is None:
            return False, "未装运行环境：缺 edge-tts 依赖（pip install edge-tts）"
        try:
            reachable = _cloud_reachable()
        except OSError as exc:
            return False, f"云端不可达：{exc}"
        if not reachable:
            return False, "云端不可达：连不上 speech.platform.bing.com:443（检查网络）"
        return True, "云端可达"

    def compute(self) -> compute.ComputeReport:
        return compute.cloud("tts.edge")

    def synthesize(self, text: str, voice: str, out_path: Path) -> Path:

        import edge_tts  # 可选依赖懒加载

        async def _save(communicate: edge_tts.Communicate, path: Path) -> None:
            await asyncio.wait_for(communicate.save(str(path)), timeout=SYNTH_TIMEOUT_S)

        async def _stream_with_cues(
            communicate: edge_tts.Communicate, path: Path
        ) -> None:
            """stream 协议合成：音频块落文件、词界事件顺手收成 cue sidecar——
            解说字幕的真实词级时间从这里来（T1 字幕批）。offset/duration 单位是
            100ns ticks（除以 1e7 得秒）。cues 是增强产物：写失败不影响音频。"""

            cues: list[dict[str, Any]] = []
            audio = bytearray()

            async def _consume() -> None:
                nonlocal cues, audio
                async for chunk in communicate.stream():
                    if chunk["type"] == "audio":
                        audio.extend(chunk["data"])
                    elif chunk["type"] == "WordBoundary":
                        cues.append(
                            {
                                "text": str(chunk["text"]),
                                "start": round(chunk["offset"] / 1e7, 3),
                                "end": round(
                                    (chunk["offset"] + chunk["duration"]) / 1e7, 3
                                ),
                            }
                        )

            await asyncio.wait_for(_consume(), timeout=SYNTH_TIMEOUT_S)
            path.write_bytes(bytes(audio))
            # 没拿到词界也落一个空边车：「有没有边车」是旧配音要不要补词界的记号
            _write_cues(path, cues)

        async def _run() -> None:
            safe_voice = _assert_edge_voice(voice)
            chunks, dropped = split_long_text(text)
            if len(chunks) <= 1:
                # 单块（含 dropped=1 的全空白文本）：整段一次请求，走词界流路径
                await _stream_with_cues(_communicate(text, safe_voice), out_path)
                return
            # 多块：逐块合成到临时目录，按序字节拼接——对调用方仍是单文件契约
            # （缓存 key 用切分前整段原文，见 base.TtsEngine.synthesize docstring）。
            # 各块 cue 随块偏移（块实测时长）合并成整段 sidecar。
            parts_dir = out_path.parent / f".{out_path.stem}.parts"
            parts_dir.mkdir(parents=True, exist_ok=True)
            try:
                pieces: list[bytes] = []
                merged_cues: list[dict[str, Any]] = []
                block_offset = 0.0
                for index, chunk in enumerate(chunks):
                    part = parts_dir / f"part-{index:04d}.mp3"
                    await _stream_with_cues(_communicate(chunk, safe_voice), part)
                    block_cues = _cues_path(part)
                    if block_cues.is_file():
                        for cue in json.loads(block_cues.read_text(encoding="utf-8")):
                            merged_cues.append(
                                {
                                    "text": cue["text"],
                                    "start": round(cue["start"] + block_offset, 3),
                                    "end": round(cue["end"] + block_offset, 3),
                                }
                            )
                    piece = part.read_bytes()
                    pieces.append(piece)
                    try:
                        block_offset += audio_duration_s(part)
                    except Exception:  # noqa: BLE001 - 探测失败按码率估（48kbit≈6KB/s）
                        block_offset += len(piece) / 6000.0
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(b"".join(pieces))
                _write_cues(out_path, merged_cues)
            finally:
                for part in parts_dir.glob("*"):
                    part.unlink(missing_ok=True)
                parts_dir.rmdir()
            if dropped:
                # 空块已丢弃并计数：诚实留痕，不静默（logger 而非 print，与管线日志同源）
                import logging

                logging.getLogger(__name__).info(
                    "edge 长文本切分丢弃 %d 个空块（%d 块合成）", dropped, len(chunks)
                )

        out_path.parent.mkdir(parents=True, exist_ok=True)
        # 免费云接口的批量限流退避（第一梯队④）：指数退避 + jitter 封顶 10s，
        # 每次尝试前再加 0~0.8s 随机前置延迟——批量出片多段并发齐射同一免费
        # 端点会被聚合限流，错开一点就少撞一轮。超时与网络类异常同款退避
        # （NoAudioReceived 是 edge-tts 被限流的典型症状，属通用异常分支）。
        import logging
        import random
        import time

        logger = logging.getLogger(__name__)
        last_exc: Exception | None = None
        for attempt in range(4):
            if attempt:
                pause = min(1.5 * 2 ** (attempt - 1) + random.random(), 10.0)
                logger.warning(
                    "edge-tts 合成失败（%s），%.1fs 后重试 (%d/3)", last_exc, pause, attempt
                )
                time.sleep(pause)
            time.sleep(random.random() * 0.8)
            try:
                asyncio.run(_run())
                return out_path
            except Exception as exc:  # noqa: BLE001 - 超时/网络/限流统一退避重试
                last_exc = exc
                out_path.unlink(missing_ok=True)
        if isinstance(last_exc, TimeoutError):
            raise EdgeTtsTimeout(
                f"edge-tts 合成超时({SYNTH_TIMEOUT_S:.0f}s，已重试 3 次)"
            ) from last_exc
        assert last_exc is not None
        raise last_exc
