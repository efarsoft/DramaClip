"""audio.cpp 本地 TTS 引擎：克隆走参考音频，情绪与定长按家族走 options。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from dramaclip.engines.tts import audiocpp_runtime, emotion
from dramaclip.engines.tts.voice_capability import CLONE_FAMILIES as _CLONE_FAMILIES
from dramaclip.engines.tts.base import EngineCaps
from dramaclip.infra import compute
from dramaclip.infra.model_manager import audio_assets, registry
from dramaclip.infra.paths import resolve_data_dir

_SYNTHESIS_TIMEOUT_S = 600.0
_COMPONENT = "tts.audiocpp"


class AudiocppEngine:
    def __init__(
        self,
        model_dir: Path,
        device: str = "auto",
        data_dir: Path | None = None,
        model: str = "",
    ) -> None:
        self._model_dir = model_dir
        self._device = compute.normalize_requested(device)
        self._data_dir = data_dir
        #: 「选为生效」写下的候选 model_id（tts.audiocpp_model）；空 = 按音色类型自动选家族
        self._model_id = model.strip()
        self._models = audiocpp_runtime.discover_models(model_dir)
        self._host: audiocpp_runtime.AudiocppHost | None = None
        self._server: audiocpp_runtime.AudiocppServer | None = None
        self._report: compute.ComputeReport | None = None

    @property
    def name(self) -> str:
        return "audiocpp"

    def _data(self) -> Path:
        return self._data_dir if self._data_dir is not None else resolve_data_dir()

    def is_available(self) -> tuple[bool, str]:
        data = self._data()
        if not audio_assets.installed(data):
            return False, "语音运行时未安装（缺主程序 audiocpp_server.exe）"
        if not self._models:
            return False, (
                f"缺模型：{self._model_dir} 下没有 "
                f"{' / '.join(audiocpp_runtime.FAMILIES)} 的 GGUF"
            )
        try:
            audiocpp_runtime.backend_for(data, self._device)
        except (RuntimeError, compute.ComputeUnavailableError) as exc:
            return False, str(exc)
        return True, "模型就绪"

    def capabilities(self) -> EngineCaps:
        available, reason = self.is_available()
        return EngineCaps(
            supports_cloning=any(family in self._models for family in _CLONE_FAMILIES),
            supports_emotion="index_tts2" in self._models,
            speed_control="native",
            available=available,
            reason=reason,
        )

    def compute(self) -> compute.ComputeReport | None:
        return self._report

    def release_worker(self) -> None:
        host, self._host = self._host, None
        if host is not None:
            host.release()
        server, self._server = self._server, None
        if server is not None:
            server.close()

    def _selected_family(self) -> str | None:
        """所选配音候选（tts.audiocpp_model）对应的家族；没选或不是本地候选 id 时 None。

        这里只认候选身份，不判落盘：候选与当前音色类型不兼容时（例如选了克隆候选
        却仍用预置音色）按音色类型回流到对应家族，不因为一个没用上的候选挡住合成。
        """
        if self._model_id == "":
            return None
        spec = next(
            (item for item in registry.builtin_specs() if item.model_id == self._model_id),
            None,
        )
        if spec is None or spec.kind != "tts" or spec.engine != "audiocpp":
            return None
        return Path(spec.placement).name

    def _require_installed(self, family: str) -> str:
        """真正要用的候选家族没落盘：明确报错，不静默换别的嗓音。"""
        if family not in self._models:
            spec = next(
                (
                    item
                    for item in registry.builtin_specs()
                    if item.kind == "tts"
                    and item.engine == "audiocpp"
                    and Path(item.placement).name == family
                ),
                None,
            )
            name = spec.name if spec is not None else family
            raise ValueError(
                f"所选配音模型「{name}」还没下载：到引擎中心下载，"
                "或对已装的模型重新点「选为生效」"
            )
        return family

    def _family_for(self, voice: str) -> str:
        selected = self._selected_family()
        if voice and Path(voice).is_file():
            if selected in _CLONE_FAMILIES:
                return self._require_installed(selected)
            for family in _CLONE_FAMILIES:
                if family in self._models:
                    return family
            raise ValueError(
                f"audio.cpp 没有可克隆的模型（需 {' / '.join(_CLONE_FAMILIES)} 的 GGUF）"
            )
        if selected == "kokoro_tts":
            return self._require_installed("kokoro_tts")
        if "kokoro_tts" in self._models:
            return "kokoro_tts"
        raise ValueError(
            "audio.cpp 预设音色需要 kokoro_tts 的 GGUF；当前 voice 不是存在的音频文件，"
            "不能当参考音频"
        )

    def selftest_voice(self, voice: str, fallback_ref: Path) -> str:
        """能力自检专用：把与当前家族不兼容的音色设置换成可合成的探针。

        自检回答的是「引擎能不能出声」，不是「用户当前音色配置对不对」。克隆家族
        （IndexTTS 等）零样本合成必须喂参考音频，设置里残留的预置音色名（或空值、
        已丢失的参考路径）硬传只会得到「不支持预置音色」这类配置报错，让新机器点
        自检永远红——此时用随包参考音顶上。用户明确选了存在的参考文件则保留，顺带
        验证其参考链路。Kokoro 预置家族反之：误传参考路径时清空，交回内置默认嗓音。

        正式合成/试听不走这里：真实配音用错音色仍要明确报错，不静默换嗓。
        """
        is_ref_file = bool(voice) and Path(voice).is_file()
        selected = self._selected_family()
        if selected == "kokoro_tts":
            return "" if is_ref_file else voice
        if selected is not None:
            return voice if is_ref_file else str(fallback_ref)
        # 未固定候选（按音色类型自动路由）：参考文件原样；预置名仅在装了 Kokoro 时成立。
        if is_ref_file:
            return voice
        if voice and "kokoro_tts" in self._models:
            return voice
        return str(fallback_ref)

    def _build_payload(
        self, family: str, text: str, voice: str, *, emo: str, duration_factor: float | None
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"model": family, "input": text}
        if voice and Path(voice).is_file():
            payload["voice_ref"] = str(Path(voice).resolve())
        elif voice.strip():
            payload["voice"] = voice.strip()
        if family != "index_tts2":
            return payload
        options: dict[str, Any] = {}
        vector = emotion.to_vector(emo)
        if any(vector):
            options["emotion_vector"] = ",".join(f"{value:g}" for value in vector)
            options["emotion_alpha"] = 1.0
        if duration_factor is not None:
            options["duration_scale"] = round(max(0.5, min(2.0, float(duration_factor))), 4)
        if options:
            payload["options"] = options
        return payload

    def _shared_host_eligible(self, data: Path) -> bool:
        expected = (data / "models" / "tts" / "audiocpp").resolve()
        try:
            return self._model_dir.resolve() == expected
        except OSError:
            return False

    def _ensure_host(self) -> audiocpp_runtime.AudiocppHost:
        if self._host is not None and self._report is not None:
            return self._host
        data = self._data()
        backend, note = audiocpp_runtime.backend_for(data, self._device)
        host = audiocpp_runtime.acquire_host(
            data, backend, requested=self._device, reason=note
        )
        self._host = host
        self._report = compute.ComputeReport(
            component=_COMPONENT,
            requested=self._device,
            resolved=backend,
            actual=backend,
            reason=note if backend == "cpu" else "",
        )
        return host

    def _ensure_server(self) -> audiocpp_runtime.AudiocppServer:
        if self._server is not None and self._report is not None:
            return self._server
        data = self._data()
        backend, note = audiocpp_runtime.backend_for(data, self._device)
        server = audiocpp_runtime.AudiocppServer(
            exe=audio_assets.server_exe(data),
            data_dir=data,
            models=self._models,
            backend=backend,
        )
        self._server = server
        self._report = compute.ComputeReport(
            component=_COMPONENT,
            requested=self._device,
            resolved=backend,
            actual=backend,
            reason=note if backend == "cpu" else "",
        )
        return server

    def synthesize(
        self,
        text: str,
        voice: str,
        out_path: Path,
        *,
        emo: str = "",
        duration_factor: float | None = None,
    ) -> Path:
        try:
            return self._synthesize_once(
                text, voice, out_path, emo=emo, duration_factor=duration_factor
            )
        except Exception as exc:  # noqa: BLE001 - 仅在降级合同内换 CPU 重试，其余原样抛
            data = self._data()
            gpu_backend = self._report.resolved if self._report is not None else ""
            if not audiocpp_runtime.cpu_fallback_allowed(
                exc, requested=self._device, backend=gpu_backend
            ):
                raise
            # 标记后释放可能已崩溃的 GPU 宿主；下一次 backend_for 直接解析到 CPU。
            audiocpp_runtime.mark_gpu_incompatible(data, gpu_backend, str(exc))
            self.release_worker()
            result = self._synthesize_once(
                text, voice, out_path, emo=emo, duration_factor=duration_factor
            )
            self._report = compute.ComputeReport(
                component=_COMPONENT,
                requested=self._device,
                resolved=gpu_backend,
                actual="cpu",
                fallback=True,
                reason=f"GPU 合成失败，已自动改用 CPU 重试：{str(exc)[:200]}",
                device="cpu",
            )
            return result

    def _synthesize_once(
        self,
        text: str,
        voice: str,
        out_path: Path,
        *,
        emo: str = "",
        duration_factor: float | None = None,
    ) -> Path:
        family = self._family_for(voice)
        payload = self._build_payload(
            family, text, voice, emo=emo, duration_factor=duration_factor
        )
        if self._shared_host_eligible(self._data()):
            audio = self._ensure_host().request_speech(
                payload, timeout=_SYNTHESIS_TIMEOUT_S
            )
        else:
            audio = self._ensure_server().request_speech(
                payload, timeout=_SYNTHESIS_TIMEOUT_S
            )
        if not audio:
            raise RuntimeError("audio.cpp 返回了空音频")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(audio)
        return out_path
