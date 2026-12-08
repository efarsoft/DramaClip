"""Paraformer 引擎（funasr 同栈）：字级时间戳原生，热词有原生槽位。

自 transcriber.py 拆出（拆分专项）：依赖 common（设备解析、文本简化、
_pair/_group_by_gap、_punc_false_alarm_silenced）与 funasr（worker 桥）
与 diarize（说话人聚类）。长音频靠 batch_size_s 动态批整集进；时间戳
是字级的——按字间静音间隙聚成句级段，供 OCR 融合与台词保护区用。
"""

from __future__ import annotations

import shutil
import wave
from pathlib import Path
from typing import Any

import numpy as np

from dramaclip.engines.analysis import pause_split
from dramaclip.engines.analysis.asr.common import (
    _CUDA_PROBLEM,
    _LOGGER,
    _adopt_loaded_device,
    _group_by_gap,
    _pair,
    _probe_cuda_op,
    _punc_false_alarm_silenced,
    _report_from_state,
    _resolve_torch_device,
    simplify,
)
from dramaclip.engines.analysis.asr.funasr import (
    _FunasrWorker,
    _inproc_funasr,
    _spawn_funasr_worker,
)
from dramaclip.engines.analysis.diarize import (
    _assign_speakers,
    _spk_spans,
    global_labels,
    install_small_sample_clustering,
)
from dramaclip.engines.analysis.models import AsrSegment, WordSpan
from dramaclip.infra import compute

# 人声语速上限（字/秒，按「首字到末字的总跨度」平均）。真机 36 集实测
# 0.4~5.6 字/秒，正常说话 4~6；整条转写按跨度平均超过 12，只可能是时间戳丢了
# 锚、文本被挤进一小段，不可能是人念出来的。
_MAX_CHARS_PER_SECOND = 12.0
# 字数不足不判：两三个字落在零点几秒里是正常短句，语速在小样本上没有意义。
_RATE_MIN_CHARS = 12


def _ensure_usable_timeline(segments: list[AsrSegment]) -> None:
    """拒绝空转写与物理上不可能的时间轴，避免坏产物继续污染规划链。

    判据是语速，不是覆盖率（2026-12-07 改）。旧判据「段数不足 5 且跨度不足全片
    1/4 即判死」两头都错：把「片头几句台词、其后长段静场」的正常稀疏语音判成
    坍缩；又因「段数 ≥5 直接放行」放过真坍缩（《颠勺》EP1：46 段挤进 11.58s）。
    语速不受段数与静场影响。按跨度平均而不按发声时长：发声时长的字速真机见过
    14 字/秒（时间段自身偏窄），拿它判会误杀。
    """
    if not segments:
        raise RuntimeError("转写结果为空：模型未返回任何可对齐台词")
    chars = sum(len(segment.text) for segment in segments)
    if chars < _RATE_MIN_CHARS:
        return
    span_s = max(segment.end for segment in segments) - min(
        segment.start for segment in segments
    )
    if span_s <= 0:
        raise RuntimeError(
            f"转写时间轴疑似坍缩：{len(segments)} 段共 {chars} 字全部落在同一时刻"
        )
    if chars / span_s > _MAX_CHARS_PER_SECOND:
        raise RuntimeError(
            f"转写时间轴疑似坍缩：{len(segments)} 段共 {chars} 字挤在 {span_s:.2f}s 内"
            f"（{chars / span_s:.0f} 字/秒，人声念不到这个语速）"
        )


class ParaformerEngine:
    """Paraformer-large（funasr 同栈）：字级时间戳原生，热词有原生槽位。

    与 SenseVoice 的两处关键差异：长音频靠 `batch_size_s` 动态批整集进；
    时间戳是字级的——按字间静音间隙聚成句级段，供 OCR 融合与台词保护区用。

    说话人分离（`spk_model_dir` 在场时启用）：funasr 的 diarization 路径
    **必须**挂 vad_model（嵌入按语音区间提取，无 vad 直接没有输入窗），
    且 spk_mode 显式走 "vad_segment"——"punc_segment"（默认值）需要标点模型，
    不装标点时会先打一条 error 日志再被库自己改回，明着写对省那条假警报。
    说话人数：`num_speakers>0` 经 `preset_spk_num` 指定，0 交给聚类自动估
    （1~15 人范围，短剧每集 2~6 人绰绰有余）。
    """

    # 字间隙超过这个数（秒）就断句：短剧台词句间停顿普遍 >0.5s，标点模型不挂
    # （那是另两笔下载），靠间隙本身就是可靠的句边界。
    _SENTENCE_GAP_S = 0.6

    supports_diarization = True  # CAM++ 聚类通道已接线（见类 docstring）
    supports_hotwords = True  # funasr 原生热词槽（generate(hotword=...)）
    # CAM++ 权重的仓库实名（registry 同名判据；funasr 本地加载默认找 model.pt）
    _CAMPP_WEIGHT = "campplus_cn_common.bin"

    def __init__(
        self,
        model_dir: Path | None = None,
        *,
        models_dir: Path | None = None,
        vad_model_dir: Path | None = None,
        spk_model_dir: Path | None = None,
        num_speakers: int = 0,
        device: str = "auto",
    ) -> None:
        resolved = model_dir if model_dir is not None else (
            models_dir / "asr" / "paraformer" if models_dir is not None else None
        )
        self._model_dir = resolved
        self._vad_model_dir = vad_model_dir
        self._spk_model_dir = spk_model_dir
        self._num_speakers = num_speakers
        self._requested = compute.normalize_requested(device)
        self._model: Any = None
        self._resolved_device: str | None = None
        self._actual_device: str | None = None
        self._fallback_reason = ""

    @property
    def name(self) -> str:
        return "paraformer"

    @property
    def diarization(self) -> bool:
        """说话人分离是否启用（由调用方决定传入 spk 模型目录与否）。"""
        return self._spk_model_dir is not None

    def speaker_centroids(
        self, wav_path: Path, spans: list[tuple[float, float, str]]
    ) -> list[dict[str, Any]] | None:
        """按已存段落的时间轴重提声纹质心：[(start, end, 角色标签)] → 每人一条。

        为什么需要它：转写时算的嵌入只在进程里活过一次，落库的只有「角色A」这种
        集内标签。而角色号跨集不可比（同一部剧第 1 集与第 9 集的角色A 不是同一个人），
        想跨集认出同一个人只能重提声纹——用库里已有的句段时间轴，不必重转写。

        每个标签取该标签所有窗的均值再归一化；立面（质心）不落库就永远只能靠重跑
        整集 ASR。取不到 CAM++ 或音频读不出时返回 None——调用方降级，不造假质心。
        """
        speaker_model = getattr(self._ensure_model(), "spk_model", None)
        if speaker_model is None or not spans:
            return None
        extracted = _sentence_embeddings(self._ensure_model(), wav_path, spans)
        if extracted is None:
            return None
        vectors, owners = extracted
        buckets: dict[str, list[int]] = {}
        seconds: dict[str, float] = {}
        for index, (start, end, label) in enumerate(spans):
            buckets.setdefault(str(label), []).append(index)
            seconds[str(label)] = seconds.get(str(label), 0.0) + max(end - start, 0.0)
        labels = np.asarray(owners, dtype="int")
        norms = np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-8)
        units = vectors / norms
        out: list[dict[str, Any]] = []
        for label, members in buckets.items():
            mask = np.isin(labels, np.asarray(members, dtype="int"))
            if not bool(mask.any()):
                continue
            block = units[mask]
            centroid = block.mean(axis=0)
            norm = float(np.linalg.norm(centroid))
            out.append(
                {
                    "label": label,
                    "centroid": (centroid / max(norm, 1e-8)).astype("float32").tolist(),
                    "seconds": round(seconds[label], 3),
                    "seg_count": len(members),
                    # 簇纯度＝本标签句嵌入两两余弦均值。真机（《莞城》）实测：
                    # 分离干净的集 0.52~0.59，塌成一团的集 0.16~0.34——塌掉的
                    # 质心是「所有人的平均」，跟谁都能到 0.8，必须靠这个数拦在
                    # 跨集对齐之外，否则一个「石头」会套满全剧。
                    "purity": round(_purity_of(block), 4),
                }
            )
        return out or None

    def transcribe(
        self, wav_path: Path, language: str = "zh", *, hotwords: str = ""
    ) -> list[AsrSegment]:
        model = self._ensure_model()
        # 说话人身份必须在全片嵌入上一次定完：停顿切分把一集切成十几个片段，
        # 每片各聚一次（嵌入 2~7 条），片与片之间的角色号互不可比——这是「全片
        # 只有角色A」的一半原因（真机 2026-12-04 第2集：9 次聚类，每次 2~7 条）。
        # 所以片段只负责文本与时间轴，聚类统一在末尾对全片嵌入做。
        try:
            clips = pause_split.speech_clips(wav_path)
        except (OSError, pause_split.PauseAnalysisUnavailable) as exc:
            # 停顿分析量不出来（文件不可读/过短）→ 退回整条直喂（分档：老路径仍可用）。
            # 只认这一类型：编程错误往这儿抛就是真失败，让它出去。
            _LOGGER.warning(
                "停顿切分退回整条直喂（%s: %s）：字级时间戳失去片段起点锚，跨停顿并句可能复现",
                type(exc).__name__,
                exc,
            )
            clips = []
        else:
            # 切分退化＝谷被 BGM 填满（《颠勺》EP1 形态的前兆）：片段顶格无真实停顿，
            # 逐段转写的防并句前提已经不成立。引擎层只作如实记录——用户的账面由
            # pipeline 的产物级坍缩检测兜（两条信号互补：这条在转写前，那条在转写后）。
            degenerate = pause_split.fill_degenerate(clips)
            if degenerate:
                _LOGGER.warning(
                    "停顿切分退化（%s）：能量谷疑被 BGM 填满，"
                    "并句/时间戳漂移风险高，建议切云端 ASR",
                    degenerate,
                )
        with _punc_false_alarm_silenced():
            if len(clips) <= 1:
                whole_segments, whole_spans, whole_embeddings = self._transcribe_one(
                    model, wav_path, language, hotwords
                )
                return _label_with_whole_episode(
                    whole_segments, whole_spans, whole_embeddings, model, wav_path
                )
            # 停顿切分：BGM 素材下 funasr 内部 VAD 分不清「人声停了」与「安静」，
            # 跨停顿并句 + 字戳插值漂移都源于整条直喂。按能量谷切短语片段逐段转写，
            # 时间戳以片段起点为锚（真实切分位置），并句/串音物理消失。
            work = wav_path.parent / f"{wav_path.stem}-clips"
            segments: list[AsrSegment] = []
            spans_all: list[tuple[float, float, int]] = []
            embeddings_all: list[Any] = []
            failures: list[str] = []
            try:
                for index, (clip, clip_path) in enumerate(
                    pause_split.split_wav(wav_path, clips, work)
                ):
                    # 切片级隔离（真机 2026-10-27 大明第8集立案）：funasr 上游
                    # sentence_postprocess 在 token 与时间戳列表不齐时 IndexError
                    # （`time_stamp[i][0]`，VAD 报 speech 的 BGM 退化切片易触发），
                    # 一个坏切片曾连坐整集。跳过该切片留痕，其余照常出词——
                    # 全部切片都失败才让最后的错误出去（诚实失败，不静默出空转写）。
                    try:
                        clip_segments, clip_spans, clip_embeddings = self._transcribe_one(
                            model, clip_path, language, hotwords
                        )
                    except Exception as exc:  # noqa: BLE001 - 上游天书在切片级收口
                        failures.append(
                            f"clip{index:02d}@{clip.start:.1f}s: "
                            f"{type(exc).__name__}: {exc}"
                        )
                        _LOGGER.warning(
                            "切片 %02d（%.1f-%.1fs）转写失败，跳过（%s: %s）",
                            index,
                            clip.start,
                            clip.end,
                            type(exc).__name__,
                            exc,
                        )
                        continue
                    for seg in clip_segments:
                        # 词级时间戳同样是 clip 相对值：只平移 start/end 会把词锚留在
                        # 片段内——refine 字流按词取时间，整份时间轴就会坍缩到首个
                        # clip 的跨度（真机第1集实锤：46 段全挤 0-11.58s）。
                        shifted_words = [
                            w.model_copy(
                                update={
                                    "start": round(w.start + clip.start, 3),
                                    "end": round(w.end + clip.start, 3),
                                }
                            )
                            for w in (seg.words or [])
                        ]
                        segments.append(
                            seg.model_copy(
                                update={
                                    "start": round(seg.start + clip.start, 3),
                                    "end": round(seg.end + clip.start, 3),
                                    "words": shifted_words,
                                }
                            )
                        )
                    spans_all.extend(
                        (start + clip.start, end + clip.start, label)
                        for start, end, label in clip_spans
                    )
                    if clip_embeddings is not None:
                        embeddings_all.append(clip_embeddings)
                if failures and not segments:
                    raise RuntimeError(
                        f"全部 {len(failures)} 个切片转写失败，首个原因：{failures[0]}"
                    )
                if failures:
                    _LOGGER.warning(
                        "停顿切分转写 %d/%d 个切片失败被跳过：%s",
                        len(failures),
                        len(failures) + len(segments),
                        "；".join(failures[:3]),
                    )
            finally:
                shutil.rmtree(work, ignore_errors=True)
            segments.sort(key=lambda s: s.start)
            return _label_with_whole_episode(
                segments, spans_all, _stack(embeddings_all), model, wav_path
            )

    def _transcribe_one(
        self, model: Any, wav_path: Path, language: str, hotwords: str
    ) -> tuple[list[AsrSegment], list[tuple[float, float, int]], Any | None]:
        """一个音频片段 → (句级段未带说话人, 说话人区间, 句级嵌入)。

        说话人标签**不在这里定**：片段内的聚类只看得见这一片的几条嵌入，片与片
        之间的角色号互不可比。调用方攒齐全片嵌入后统一聚类（见
        ``_label_with_whole_episode``）。
        """
        with _punc_false_alarm_silenced():
            raw = model.generate(
                input=str(wav_path),
                batch_size_s=300,  # 长音频动态批：整集 wav 一次进，按 300s 预算切批
                hotword=hotwords or None,  # paraformer 原生热词槽（热词反哺直接受益）
                # 必须显式要时间戳：不传时 funasr 只回 {key,text}，_parse_paraformer
                # 对无时间戳条目整条丢弃 → 全文静默变空（2026-09-24 真样例实测）。
                output_timestamp=True,
                **(
                    {"preset_spk_num": self._num_speakers}
                    if self.diarization and self._num_speakers > 0
                    else {}
                ),
            )
        segments = _parse_paraformer(raw, self._SENTENCE_GAP_S)
        _ensure_usable_timeline(segments)
        return segments, _spk_spans(raw), _spk_embeddings(raw)

    def _ensure_model(self) -> Any:
        if self._model is None:
            auto_model = _inproc_funasr()
            if auto_model is None:
                self._model = self._venv_model()
                return self._model
            spk_kwargs: dict[str, Any] = {}
            if self.diarization:
                spk_dir = self._spk_model_dir
                vad_dir = self._vad_model_dir
                assert spk_dir is not None  # diarization=True 的定义就是这个字段在场
                spk_kwargs["vad_model"] = (
                    str(vad_dir) if vad_dir is not None and vad_dir.is_dir() else "fsmn-vad"
                )
                if spk_dir.is_dir():
                    spk_kwargs["spk_model"] = str(spk_dir)
                    # funasr 本地目录加载把权重名硬编码成 model.pt（download_from_hub
                    # 的断言），CAM++ 的权重实名是 campplus_cn_common.bin——经
                    # spk_kwargs 组件通道用 init_param 指路（绝对路径绕开 CWD 相对
                    # 解析）。不能放顶层 kwargs：那里会把 cam++ 权重喂给主模型。
                    weight = spk_dir / self._CAMPP_WEIGHT
                    if weight.is_file():
                        spk_kwargs["spk_kwargs"] = {"init_param": str(weight)}
                else:
                    spk_kwargs["spk_model"] = "cam++"
                spk_kwargs["spk_mode"] = "vad_segment"
            device = _resolve_torch_device(self._requested)
            self._resolved_device = compute.device_kind(device)
            if device.startswith("cuda") or device.startswith("xpu"):
                problem = _probe_cuda_op(device)
                if problem:
                    if self._requested in ("cuda", "gpu", "xpu"):
                        raise compute.ComputeUnavailableError(
                            f"Paraformer 请求 {self._requested}，但 {device} 不可计算：{problem}"
                        )
                    _LOGGER.warning("Paraformer GPU 探针失败回退 CPU：%s", problem)
                    self._actual_device = "cpu"
                    self._fallback_reason = problem
                    device = "cpu"
            if device == "cpu" and self._requested in ("cuda", "gpu", "xpu"):
                # 承诺/钉子在拉起 funasr 之前拦：不许静默落 CPU
                raise compute.ComputeUnavailableError(
                    f"Paraformer 请求 {self._requested}，本机没有可用的 GPU 线路"
                )
            model_id = str(self._model_dir) if (
                self._model_dir is not None and self._model_dir.is_dir()
            ) else "iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
            kwargs: dict[str, Any] = {
                "model": model_id,
                "disable_update": True,  # 启动期联网检查版本：桌面应用不联网也能转写
                "device": device,
                **spk_kwargs,
            }
            try:
                self._model = auto_model(**kwargs)
            except Exception as exc:  # noqa: BLE001 - CUDA 类失败按请求语义处理
                if device == "cpu" or not _CUDA_PROBLEM.search(str(exc)):
                    raise
                if self._requested in ("cuda", "gpu"):
                    raise compute.ComputeUnavailableError(
                        f"Paraformer 请求 {self._requested}，加载失败：{type(exc).__name__}: {exc}"
                    ) from exc
                _LOGGER.warning("Paraformer CUDA 加载失败回退 CPU：%s", str(exc)[:160])
                self._actual_device = "cpu"
                self._fallback_reason = f"{type(exc).__name__}: {exc}"
                kwargs["device"] = "cpu"
                self._model = auto_model(**kwargs)
            else:
                self._actual_device, reason = _adopt_loaded_device(
                    "Paraformer", self._requested, device, self._model
                )
                if reason:
                    self._fallback_reason = reason
                elif not self._fallback_reason:
                    self._resolved_device = self._actual_device
        # 小样本聚类兜底（装不上=模型没有聚类后端，无影响）：funasr 的
        # 「嵌入<20 全判一人」硬门槛在重 BGM 的短剧集上必踩，0.2.5 装测实锤
        install_small_sample_clustering(self._model)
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
        model_id = str(self._model_dir) if (
            self._model_dir is not None and self._model_dir.is_dir()
        ) else "iic/speech_paraformer-large_asr_nat-zh-cn-16k-common-vocab8404-pytorch"
        worker = _spawn_funasr_worker({
            "engine": "paraformer",
            "model": model_id,
            "device": self._requested,
            "vad_model_dir": str(self._vad_model_dir) if self._vad_model_dir else None,
            "spk_model_dir": str(self._spk_model_dir) if self._spk_model_dir else None,
        })
        self._adopt_worker_hello(worker)
        _LOGGER.info(
            "Paraformer 走本地运行环境 worker（device=%s diarization=%s）",
            worker.device, self.diarization,
        )
        return worker

    def _adopt_worker_hello(self, worker: _FunasrWorker) -> None:
        hello = worker.ready
        self._resolved_device = compute.device_kind(
            str(hello.get("resolved") or worker.device)
        )
        self._actual_device = compute.device_kind(worker.device)
        self._fallback_reason = (
            str(hello.get("reason") or "") if hello.get("fallback") else ""
        )


def _spk_embeddings(raw: list) -> Any | None:  # type: ignore[type-arg]
    """funasr 结果里的句级说话人嵌入（n_utt × D）；没有（未挂 spk 模型）回 None。"""
    for item in raw:
        if not isinstance(item, dict):
            continue
        embedding = item.get("spk_embedding")
        if embedding is None:
            continue
        try:
            if hasattr(embedding, "detach"):
                embedding = embedding.detach().cpu().numpy()
            return np.asarray(embedding, dtype="float32")
        except (TypeError, ValueError, RuntimeError):
            return None
    return None


def _read_wav_mono(wav_path: Path) -> tuple[Any, int] | None:
    """读 16k 单声道 wav → (float32 归一化波形, 采样率)；读不了回 None。"""
    try:
        with wave.open(str(wav_path)) as handle:
            rate = int(handle.getframerate() or 0)
            frames = handle.readframes(handle.getnframes())
            width = handle.getsampwidth()
    except (OSError, wave.Error, EOFError):
        return None
    if rate <= 0 or width != 2 or not frames:
        return None
    return np.frombuffer(frames, dtype="int16").astype("float32") / 32768.0, rate


def _sentence_embeddings(
    model: Any, wav_path: Path, spans: list[tuple[float, float, Any]]
) -> tuple[Any, Any] | None:
    """按已存句段逐句提 CAM++ 嵌入，连同「属于哪句」一起返回。

    funasr 的返回值里没有嵌入（`spk_embedding` 只在它内部用），但它把 CAM++
    模型挂在 ``model.spk_model`` 上——自己再送一次即可。真机对比（《莞城》三集，
    2026-12-05）：1.5s 滑窗的簇内一致性 0.28~0.52，整句送 0.34~0.59，句子越长越
    稳；且整句一次前向比一句拆六窗快五倍。太短的段（<0.2s）提不出稳定声纹，
    直接丢——让它参与平均只会把质心拖向「平均人」。
    """
    speaker_model = getattr(model, "spk_model", None)
    if speaker_model is None:
        return None
    inference = getattr(speaker_model, "inference", None)
    if inference is None:
        return None
    loaded = _read_wav_mono(wav_path)
    if loaded is None:
        return None
    audio, rate = loaded
    try:
        device = str(next(speaker_model.parameters()).device)
    except (AttributeError, StopIteration, TypeError):
        return None
    vectors: list[Any] = []
    owners: list[int] = []
    minimum = int(rate * 0.2)  # 太短的一句提不出稳定声纹：跳过这句，不污染簇心
    for index, (start, end, _label) in enumerate(spans):
        lo = max(0, int(start * rate))
        hi = min(audio.size, int(end * rate))
        if hi - lo < minimum:
            continue
        try:
            # CAM++ 的 inference 一次只认一条（传多条只回第一条），且裸 1-D
            # 数组会取错维：统一包成 batch 形状的单元素 list 送。
            results, _meta = inference([audio[lo:hi]], fs=rate, device=device)
            tensor = results[0]["spk_embedding"]
            vector = tensor.detach().cpu().numpy().reshape(-1)
        except (AttributeError, IndexError, KeyError, RuntimeError, TypeError):
            return None
        vectors.append(vector / max(float(np.linalg.norm(vector)), 1e-8))
        owners.append(index)
    if not vectors:
        return None
    return np.vstack(vectors).astype("float32"), np.array(owners, dtype="int")


def _purity_of(block: Any) -> float:
    """一簇嵌入的平均两两余弦；单句簇没有「内部一致」可言，记 0。"""
    count = int(block.shape[0])
    if count < 2:
        return 0.0
    similarity = block @ block.T
    upper = similarity[np.triu_indices(count, k=1)]
    return float(upper.mean()) if upper.size else 0.0


def _vote_sentences(labels: Any, owners: Any, count: int) -> Any:
    """窗级标签按句投票成句级标签（平票取先出现的那一簇，结果确定）。"""
    votes: list[dict[int, int]] = [{} for _ in range(count)]
    for label, owner in zip(labels.tolist(), owners.tolist(), strict=True):
        bucket = votes[owner]
        bucket[label] = bucket.get(label, 0) + 1
    chosen = []
    for bucket in votes:
        if not bucket:
            chosen.append(0)
            continue
        ranked = sorted(bucket.items(), key=lambda item: (-item[1], item[0]))
        chosen.append(int(ranked[0][0]))
    return np.array(chosen, dtype="int")


def _stack(parts: list[Any]) -> Any | None:
    """各片嵌入按顺序拼成整集矩阵；一片缺就整体放弃（不做半截聚类）。"""
    if not parts:
        return None
    try:
        return np.vstack(parts)
    except ValueError:
        return None


def _spectral_of(model: Any) -> Any | None:
    """取 funasr 聚类后端的谱聚类入口（我们的包装类持有 inner）。"""
    backend = getattr(model, "cb_model", None)
    inner = getattr(backend, "_inner", backend)
    return getattr(inner, "spectral_cluster", None)


def _label_with_whole_episode(
    segments: list[AsrSegment],
    spans: list[tuple[float, float, int]],
    embeddings: Any | None,
    model: Any,
    wav_path: Path,
) -> list[AsrSegment]:
    """用全片嵌入定说话人，再按时间重叠落回每个句级段。

    嵌入优先取 funasr 返回的（测试桩/funasr 新版本可能回传，一句一个）；没有就
    按 spans 切 1.5s 滑窗现算，窗级聚类后按句投票——句数少的小集靠每句多几个
    样本才估得稳人数。两条路都拿不到嵌入、或条数对不上时退回片段内的局部分簇
    结果（角色号不跨片一致，但仍有标签）。
    """
    if not spans:
        return segments
    spectral = _spectral_of(model)
    if spectral is None:
        return _assign_speakers(segments, spans)
    extracted: tuple[Any, Any] | None = None
    labels: Any | None = None
    if embeddings is not None and len(spans) == int(embeddings.shape[0]):
        labels = global_labels(embeddings, spectral)
    else:
        extracted = _sentence_embeddings(model, wav_path, spans)
        if extracted is not None:
            windows, owners = extracted
            labels = _vote_sentences(global_labels(windows, spectral), owners, len(spans))
    if labels is None or len(labels) != len(spans):
        return _assign_speakers(segments, spans)
    merged = [(start, end, int(labels[index])) for index, (start, end, _) in enumerate(spans)]
    return _assign_speakers(segments, merged)


def _parse_paraformer(raw: list, gap_s: float) -> list[AsrSegment]:  # type: ignore[type-arg]
    """[{text, timestamp:[[beg_ms,end_ms], ...]}] → 句级段（按字间隙聚句 + 字级 words）。

    text 与 timestamp 逐字配对；长度对不上时按可配对的前缀走、剩余文本并入末字
    的跨度——文本一个不丢，边界取实测值（量不到的不编）。
    """
    segments: list[AsrSegment] = []
    for item in raw:
        text = str(item.get("text", "")).strip()
        timestamps = [span for span in (item.get("timestamp") or []) if len(span) == 2]
        if not text or not timestamps:
            continue
        chars = [ch for ch in text if not ch.isspace()]
        words = [
            WordSpan(start=beg_ms / 1000, end=end_ms / 1000, word=char)
            for char, (beg_ms, end_ms) in _pair(chars, timestamps)
        ]
        for run in _group_by_gap(words, gap_s):
            segments.append(
                AsrSegment(
                    start=run[0].start,
                    end=run[-1].end,
                    text=simplify("".join(w.word for w in run)),
                    words=list(run),
                )
            )
    return segments
