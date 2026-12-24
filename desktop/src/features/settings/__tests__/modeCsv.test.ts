import { describe, expect, it } from 'vitest';
import { joinModeCsv, parseModeCsv } from '../modeCsv';

describe('parseModeCsv', () => {
  it('空值与空白返回空数组', () => {
    expect(parseModeCsv(undefined)).toEqual([]);
    expect(parseModeCsv(null)).toEqual([]);
    expect(parseModeCsv('   ,， ')).toEqual([]);
  });

  it('兼容中英文逗号、去除空白并保序去重', () => {
    expect(parseModeCsv(' raw_clip，cross_narration, raw_clip ,')).toEqual([
      'raw_clip',
      'cross_narration',
    ]);
  });
});

describe('joinModeCsv', () => {
  it('过滤空白并以英文逗号拼接', () => {
    expect(joinModeCsv([' raw_clip ', '', 'cross_narration'])).toBe(
      'raw_clip,cross_narration',
    );
    expect(joinModeCsv([])).toBe('');
  });

  it('解析后再拼接保持幂等', () => {
    const raw = 'a，b, a';
    expect(joinModeCsv(parseModeCsv(raw))).toBe('a,b');
  });
});
