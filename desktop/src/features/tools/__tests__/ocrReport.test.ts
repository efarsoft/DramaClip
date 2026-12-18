import { describe, expect, it } from 'vitest';
import { extractOcrNotice, parseOcrReport } from '../ocrReport';

describe('parseOcrReport', () => {
  it('读取合法状态与可选字段（snake_case → camelCase）', () => {
    expect(
      parseOcrReport({
        ocr: { status: 'error', bars: 0, error_kind: 'RuntimeError' },
      }),
    ).toEqual({ status: 'error', bars: 0, errorKind: 'RuntimeError' });
  });

  it.each([
    ['null 结果', null],
    ['空对象', {}],
    ['ocr 为 null', { ocr: null }],
    ['未知状态', { ocr: { status: 'made_up' } }],
    ['结果是字符串', 'completed'],
  ])('脏数据返回 null：%s', (_label, input) => {
    expect(parseOcrReport(input)).toBeNull();
  });

  it('非法数值/空错误名只丢弃可选字段，不影响合法状态', () => {
    expect(
      parseOcrReport({ ocr: { status: 'aligned', bars: Number.NaN, error_kind: '' } }),
    ).toEqual({ status: 'aligned', bars: undefined, errorKind: undefined });
  });
});

describe('extractOcrNotice', () => {
  it('为视频各结果态给出对应说明', () => {
    expect(extractOcrNotice({ ocr: { status: 'aligned', bars: 2 } })?.text).toContain(
      '硬字幕分行与时间轴',
    );
    expect(extractOcrNotice({ ocr: { status: 'no_subtitle_band' } })?.text).toContain(
      '未检测到稳定硬字幕带',
    );
    expect(extractOcrNotice({ ocr: { status: 'no_evidence' } })?.text).toContain(
      '未能对齐',
    );
    expect(extractOcrNotice({ ocr: { status: 'disabled' } })?.text).toContain('OCR 已关闭');
  });

  it('异常态带后端异常类名并使用 error 色调', () => {
    const notice = extractOcrNotice({
      ocr: { status: 'error', error_kind: 'RuntimeError' },
    });
    expect(notice?.tone).toBe('error');
    expect(notice?.text).toContain('RuntimeError');
    expect(notice?.text).toContain('回落语音转写');
  });

  it('纯音频、旧产物（无 ocr 字段）与脏数据不提示', () => {
    expect(extractOcrNotice({ ocr: { status: 'skipped_audio' } })).toBeNull();
    expect(extractOcrNotice({ text: '旧版本产物' })).toBeNull();
    expect(extractOcrNotice(null)).toBeNull();
  });
});
