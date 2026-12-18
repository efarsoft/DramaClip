/** 视频提取 meta.ocr 的前端只读模型与文案映射。
 *
 * 该字段是工具箱作业 meta.json 里的自由 JSON（tools.get_result 透传，未进协议生成类型），
 * 因此在工具特性内做运行时窄化：旧产物、纯音频或脏字段一律按「无提示」处理，
 * 不让结果区因为一个可选统计字段崩掉。
 */

export type OcrStatus =
  | 'aligned'
  | 'no_subtitle_band'
  | 'no_evidence'
  | 'error'
  | 'disabled'
  | 'skipped_audio';

export interface OcrReport {
  readonly status: OcrStatus;
  /** 本次识别到的字幕条数（融合前）。 */
  readonly bars?: number;
  /** status=error 时的后端异常类名。 */
  readonly errorKind?: string;
}

export interface OcrNotice {
  readonly tone: 'muted' | 'error';
  readonly text: string;
}

const OCR_STATUSES: readonly OcrStatus[] = [
  'aligned',
  'no_subtitle_band',
  'no_evidence',
  'error',
  'disabled',
  'skipped_audio',
];

/** 从 get_result 的完整 result 中解析 ocr 账；任何不符都返回 null。 */
export function parseOcrReport(result: unknown): OcrReport | null {
  if (typeof result !== 'object' || result === null) return null;
  const raw = (result as { ocr?: unknown }).ocr;
  if (typeof raw !== 'object' || raw === null) return null;
  const record = raw as Record<string, unknown>;
  if (typeof record.status !== 'string' || !OCR_STATUSES.includes(record.status as OcrStatus)) {
    return null;
  }
  const bars =
    typeof record.bars === 'number' && Number.isFinite(record.bars) ? record.bars : undefined;
  const errorKind =
    typeof record.error_kind === 'string' && record.error_kind !== ''
      ? record.error_kind
      : undefined;
  return { status: record.status as OcrStatus, bars, errorKind };
}

/** 把 OCR 账映射成结果区一行说明；纯音频等无需打扰的状态返回 null。 */
export function ocrNotice(report: OcrReport | null): OcrNotice | null {
  if (report === null) return null;
  switch (report.status) {
    case 'aligned':
      return { tone: 'muted', text: '已结合硬字幕分行与时间轴；文案文本以语音转写为准。' };
    case 'no_subtitle_band':
      return { tone: 'muted', text: '未检测到稳定硬字幕带，按语音转写。' };
    case 'no_evidence':
      return { tone: 'muted', text: '字幕与语音未能对齐，按语音转写显示。' };
    case 'error':
      return {
        tone: 'error',
        text: `硬字幕识别异常（${report.errorKind ?? '未知错误'}），已回落语音转写。`,
      };
    case 'disabled':
      return {
        tone: 'muted',
        text: '硬字幕 OCR 已关闭，仅使用语音转写（设置 → 素材分析）。',
      };
    case 'skipped_audio':
      return null;
    default:
      return null;
  }
}

/** 一步从作业 result 取可渲染提示（旧产物/音频/脏数据均为 null）。 */
export function extractOcrNotice(result: unknown): OcrNotice | null {
  return ocrNotice(parseOcrReport(result));
}
