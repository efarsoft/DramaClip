import type { PlanData, PromoTask, TimelineSegment } from '@dramaclip/protocol';

type UnknownRecord = Record<string, unknown>;

export function isRecord(value: unknown): value is UnknownRecord {
  return typeof value === 'object' && value !== null;
}

export function isUnknownArray(value: unknown): value is unknown[] {
  return Array.isArray(value);
}

/** 仓储会把坏 JSON 降级为 {}；所有读侧都从这里取得运行时真实形状。 */
export function planDataRecord(value: unknown): UnknownRecord {
  return isRecord(value) ? value : {};
}

function isNarrationText(value: unknown): value is PlanData['narration_texts'][number] {
  if (!isRecord(value)) return false;
  return (
    typeof value.id === 'string'
    && typeof value.text === 'string'
    && (value.voice === undefined || typeof value.voice === 'string')
    && (value.audio_path === undefined || typeof value.audio_path === 'string')
    && (value.duration === undefined || typeof value.duration === 'number')
  );
}

function isTimelineSegment(value: unknown): value is TimelineSegment {
  if (!isRecord(value)) return false;
  const transition = value.transition;
  const subtitle = value.subtitle_text;
  return (
    typeof value.episode_id === 'string'
    && typeof value.start === 'number'
    && typeof value.end === 'number'
    && (value.audio === 'original' || value.audio === 'narration' || value.audio === 'ducked')
    && (
      transition === undefined
      || transition === 'cut'
      || transition === 'fade'
      || transition === 'black'
      || transition === 'flash'
    )
    && (subtitle === undefined || subtitle === null || typeof subtitle === 'string')
  );
}

export function narrationTextsOf(value: unknown): PlanData['narration_texts'] {
  const texts = planDataRecord(value).narration_texts;
  return isUnknownArray(texts) ? texts.filter(isNarrationText) : [];
}

export function timelineOf(value: unknown): PlanData['timeline'] {
  const timeline = planDataRecord(value).timeline;
  return isUnknownArray(timeline) ? timeline.filter(isTimelineSegment) : [];
}

export function promoTaskOf(value: unknown): PromoTask | '' {
  const task = planDataRecord(value).promo_task;
  return task === 'pull_new' || task === 'follow_next' || task === 'retain' ? task : '';
}
