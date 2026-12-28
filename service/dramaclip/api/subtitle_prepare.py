"""导出字幕准备：逐集字幕带/擦除矩形/驻留窗、原声台词字幕与旁白字幕。

从 `api/export_render.py` 抽出（P3 第三刀第二段）。本模块只负责“字幕怎么准备”，
不碰 FFmpeg 参数、BGM、音色与编码；`render_export` 把两个回调交给编码器，
渲染成功后用本对象的 `burned_lines` 写成片逐句时间轴。
"""

from __future__ import annotations

import json
from typing import Any

from dramaclip.api.context import AppContext
from dramaclip.api.export_audit import _clock_audit
from dramaclip.api.export_covers import (
    SubtitleCover,
    _dialogue_ass_lines,
    _subtitle_cover,
    crop_dialogue_lines,
)
from dramaclip.api.render_inputs import _narration_lines
from dramaclip.engines.analysis.dialogue_windows import (
    as_speech_zones,
    merge_span_groups,
    timed_spans_from_json,
)
from dramaclip.engines.analysis.models import SpeechZone
from dramaclip.engines.narration import mode_templates
from dramaclip.engines.narration.models import PlanData, TimelineSegment
from dramaclip.engines.subtitle import presets as subtitle_presets
from dramaclip.engines.subtitle.ass_generator import (
    Canvas,
    build_ass,
    line_char_cap,
    split_subtitle_text,
)
from dramaclip.infra.storage.repos import analysis as analysis_repo


class SubtitlePreparer:
    """一集成片的字幕数据与两个段级回调（旁白字幕 / 原声台词字幕）。"""

    def __init__(
        self,
        context: AppContext,
        plan_data: PlanData,
        export_id: str,
        out_size: tuple[int, int],
        *,
        card_id: str | None = None,
        variant_flavor: str | None = None,
    ) -> None:
        self.context = context
        self.plan_data = plan_data
        self.export_id = export_id
        self.out_size = out_size
        self.variant_flavor = variant_flavor
        preset_id = context.settings.get("subtitle.default_preset")
        if card_id:
            # 出片模板卡自带字幕预设：冻结快照的参数优先于全局默认（金句大字= climax）
            override = mode_templates.resolve_plan(
                self.plan_data, context.settings, fallback_id=card_id
            ).params.get("subtitle.default_preset")
            if override:
                preset_id = override
        self.preset = subtitle_presets.get_preset(preset_id)
        self.canvas = Canvas(*out_size)
        # 台词保护区的库内兜底源：分析层 asr_segments 按集预取一次。
        # 优先级在编码器里判：源视频同名 .srt（人工校对过的手工字幕）优先，
        # 该文件不存在时才回退用这里预取的 ASR 区（见 encoder.export_plan 的 zones_cache）
        self.dialogue_zones: dict[str, list[SpeechZone]] = {}
        # 原声段台词字幕的源（批次二）：同一份 asr_segments JSON 的**原始 dict** 视图，
        # 带 text/words（SpeechZone 只有 start/end，是 jitter 保护区的最小形状，不改它）。
        self.dialogue_items: dict[str, list[dict[str, Any]]] = {}
        self.subtitle_bands: dict[str, tuple[float, float]] = {}
        # 行级擦除矩形（2026-10-07 业主追加：只擦检测到的文字行，不擦整带）
        self.subtitle_line_rects: dict[str, list[tuple[float, float]]] = {}
        # 台词驻留窗（2026-10-09 业主追加：擦除只在有字的那几秒挂）：episode_id → 源绝对秒
        self.subtitle_erase_windows: dict[str, list[tuple[float, float]]] = {}
        # 逐段收下的**段内相对**字幕行，出片后按 Phase B 实测偏移搬到成片刻度（H1）
        self.burned_lines: dict[int, list[tuple[float, float, str]]] = {}
        # 台词时钟对账（立案④）：逐段记 (烧录行数, 可对照行数, 零重叠行数)，出片后汇总一条明账。
        self.clock_stats: list[tuple[int, int, int]] = []
        self._load_episode_subtitles()

    def _load_episode_subtitles(self) -> None:
        for segment in self.plan_data.timeline:
            episode_id = segment.episode_id
            if episode_id in self.dialogue_zones:
                continue
            record = analysis_repo.get(self.context.conn, episode_id)
            if record is None:
                continue
            cover = _subtitle_cover(record)
            if cover.band is not None:
                self.subtitle_bands[episode_id] = cover.band
            if cover.line_rects:
                self.subtitle_line_rects[episode_id] = list(cover.line_rects)
            if cover.dwell_windows:
                self.subtitle_erase_windows[episode_id] = list(cover.dwell_windows)
            raw_asr = record.get("asr_segments")
            try:
                asr_items = json.loads(raw_asr) if raw_asr else []
            except (TypeError, json.JSONDecodeError):
                asr_items = []
            if not isinstance(asr_items, list):
                asr_items = []

            # 压底/字幕保护只需要“有人说话”的时间窗：ASR 漏转时用 OCR 字幕驻留窗补上。
            # dialogue_items 仍只保留 ASR 原文与词戳，OCR 文本不能冒充转写台词。
            spans = merge_span_groups(
                asr_items, timed_spans_from_json(record.get("ocr_segments"))
            )
            zones = as_speech_zones(spans)
            if zones:
                self.dialogue_zones[episode_id] = zones

            items = [
                item
                for item in asr_items
                if isinstance(item, dict)
                and isinstance(item.get("start"), (int, float))
                and not isinstance(item.get("start"), bool)
                and isinstance(item.get("end"), (int, float))
                and not isinstance(item.get("end"), bool)
                and float(item["end"]) > float(item["start"])
            ]
            if items:
                self.dialogue_items[episode_id] = items

    def _cover_rect(self, episode_id: str) -> tuple[float, float] | None:
        """压位定位的目标矩形（并集口径的唯一实现处见 `SubtitleCover.cover_rect`）。"""
        return SubtitleCover(
            band=self.subtitle_bands.get(episode_id),
            line_rects=tuple(self.subtitle_line_rects.get(episode_id) or ()),
        ).cover_rect

    def burn_subtitle(self, segment_index: int, text: str, duration_s: float) -> str:
        """生成段级 ass 文件并返回路径（相对时间轴 0→duration）。

        长文案拆成多行字幕——整段一行会溢出画面。行时间有词界 cue 就跟实际念出的
        字走，没有就按字数比例分配；亮不够的行延到读得过来为止。
        每行几个字的上限问预设要（`line_char_cap`）：字号 64 与字号 96 能塞进同一幅
        1080 宽的画框的字数不是一回事，写死一个数的话大字号预设会「拆了，但每条照样放
        不下」，真机烧出来整行向两侧溢出、首尾被画框切掉（实测）。
        """
        ass_dir = self.context.work_dir / "export" / self.export_id
        ass_dir.mkdir(parents=True, exist_ok=True)
        ass_path = ass_dir / f"seg_{segment_index:03d}.ass"
        cap = line_char_cap(self.preset, self.canvas)
        # 词界 cue 优先（T1 字幕批）：段落配音旁有 .cues.json（edge stream 词界）
        # 时按真实词时切行；无 cue（audio.cpp 等引擎）回退按字数比例。
        lines = _narration_lines(self.plan_data, segment_index, text, cap, duration_s)

        self.burned_lines[segment_index] = [
            (float(line["start"]), float(line["end"]), str(line["text"])) for line in lines
        ]
        ass_path.write_text(
            build_ass(
                lines,
                self.preset,
                source_band=self._cover_rect(
                    self.plan_data.timeline[segment_index].episode_id
                    if 0 <= segment_index < len(self.plan_data.timeline)
                    else ""
                ),
                play_res=self.out_size,
            ),
            encoding="utf-8",
        )
        return str(ass_path)

    def dialogue_subtitle(self, segment_index: int, win_start: float, win_end: float) -> str | None:
        """原声段台词字幕（批次二·方案 B 的回调实现）：ASR 句按实际切割窗口做词级
        裁剪，写成段级 ass（相对时间轴 0→窗口长），窗口内没台词返回 None（不烧）。

        窗口是 encoder 传的 **safe_times 之后的真实切点**：抖动挪过的段，按声明
        start/end 预生成的字幕会整体错位，所以裁剪必须在这里做、拿这个窗口做。
        """
        if not (0 <= segment_index < len(self.plan_data.timeline)):
            return None
        segment = self.plan_data.timeline[segment_index]
        episode_id = segment.episode_id
        quote = str(segment.subtitle_text or "").strip()
        if self.variant_flavor == "quote_card" and quote:
            return self._quote_card_subtitle(segment_index, segment, quote, win_start, win_end)
        items = self.dialogue_items.get(episode_id) or []
        cropped = crop_dialogue_lines(items, win_start, win_end)
        if not cropped:
            return None
        cap = line_char_cap(self.preset, self.canvas)
        lines: list[dict[str, Any]] = []
        for item in cropped:
            lines.extend(_dialogue_ass_lines(item, cap))
        if not lines:
            return None
        self.burned_lines[segment_index] = [
            (float(line["start"]), float(line["end"]), str(line["text"])) for line in lines
        ]
        ass_dir = self.context.work_dir / "export" / self.export_id
        ass_dir.mkdir(parents=True, exist_ok=True)
        ass_path = ass_dir / f"seg_{segment_index:03d}.ass"
        ass_path.write_text(
            build_ass(
                lines, self.preset, source_band=self._cover_rect(episode_id), play_res=self.out_size
            ),
            encoding="utf-8",
        )
        checked, stray = _clock_audit(
            cropped, win_start, self.subtitle_erase_windows.get(episode_id) or []
        )
        self.clock_stats.append((len(cropped), checked, stray))
        return str(ass_path)

    def _quote_card_subtitle(
        self,
        segment_index: int,
        segment: TimelineSegment,
        text: str,
        win_start: float,
        win_end: float,
    ) -> str | None:
        """金句大字卡：整段只烧该段最强的一句（已回链原台词），按字数比例占满窗口。"""
        cap = line_char_cap(self.preset, self.canvas)
        chunks = split_subtitle_text(text, cap)
        total = sum(len(chunk) for chunk in chunks)
        duration = max(win_end - win_start, 0.0)
        if total <= 0 or duration <= 0:
            return None
        lines: list[dict[str, Any]] = []
        cursor = 0.0
        for chunk in chunks:
            span = duration * len(chunk) / total
            lines.append(
                {
                    "start": cursor,
                    "end": cursor + span,
                    "text": chunk,
                    "emotion_label": segment.emotion_label,
                    "speaker_label": segment.speaker_label,
                }
            )
            cursor += span
        self.burned_lines[segment_index] = [
            (float(line["start"]), float(line["end"]), str(line["text"])) for line in lines
        ]
        ass_dir = self.context.work_dir / "export" / self.export_id
        ass_dir.mkdir(parents=True, exist_ok=True)
        ass_path = ass_dir / f"seg_{segment_index:03d}.ass"
        ass_path.write_text(
            build_ass(
                lines,
                self.preset,
                source_band=self._cover_rect(segment.episode_id),
                play_res=self.out_size,
            ),
            encoding="utf-8",
        )
        checked, stray = _clock_audit(
            lines, win_start, self.subtitle_erase_windows.get(segment.episode_id) or []
        )
        self.clock_stats.append((len(lines), checked, stray))
        return str(ass_path)
