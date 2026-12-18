import { describe, expect, it } from 'vitest';
import { whenLabel } from '../relativeTime';

const NOW = 1_760_000_000_000;
const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;

describe('whenLabel', () => {
  it('不足一分钟说刚刚', () => {
    expect(whenLabel(NOW - 30_000, NOW)).toBe('刚刚');
  });

  it('时钟被往前调过也不输出负数', () => {
    expect(whenLabel(NOW + 5 * MINUTE, NOW)).toBe('刚刚');
  });

  it('分钟、小时、昨天、天四档各自成立且边界不重叠', () => {
    expect(whenLabel(NOW - MINUTE, NOW)).toBe('1 分钟前');
    expect(whenLabel(NOW - 59 * MINUTE, NOW)).toBe('59 分钟前');
    expect(whenLabel(NOW - HOUR, NOW)).toBe('1 小时前');
    expect(whenLabel(NOW - 23 * HOUR, NOW)).toBe('23 小时前');
    expect(whenLabel(NOW - DAY, NOW)).toBe('昨天');
    expect(whenLabel(NOW - 47 * HOUR, NOW)).toBe('昨天');
    expect(whenLabel(NOW - 2 * DAY, NOW)).toBe('2 天前');
  });

  it('昨天档可带钟点（最近成片口径），默认不带', () => {
    const at = NOW - 30 * HOUR;
    expect(whenLabel(at, NOW)).toBe('昨天');
    const clock = new Date(at);
    const hh = String(clock.getHours()).padStart(2, '0');
    const mm = String(clock.getMinutes()).padStart(2, '0');
    expect(whenLabel(at, NOW, { yesterdayClock: true })).toBe(`昨天 ${hh}:${mm}`);
  });
});
