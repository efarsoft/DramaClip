// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import {
  DEFAULT_AUTO_BATCH_CAP,
  MAX_AUTO_BATCH_CAP,
  clampBatchCap,
  readAutoExportGranted,
  readBatchCap,
  writeAutoExportGranted,
  writeBatchCap,
} from '../autoExportPrefs';

beforeEach(() => {
  window.localStorage.clear();
});

afterEach(() => {
  window.localStorage.clear();
});

describe('clampBatchCap', () => {
  it('整数限制在 1..20，小数向下取整', () => {
    expect(clampBatchCap(3)).toBe(3);
    expect(clampBatchCap(0)).toBe(1);
    expect(clampBatchCap(-5)).toBe(1);
    expect(clampBatchCap(21)).toBe(MAX_AUTO_BATCH_CAP);
    expect(clampBatchCap(2.9)).toBe(2);
  });

  it('非数字与非有限值回落保守默认', () => {
    expect(clampBatchCap('3')).toBe(DEFAULT_AUTO_BATCH_CAP);
    expect(clampBatchCap(null)).toBe(DEFAULT_AUTO_BATCH_CAP);
    expect(clampBatchCap(Number.NaN)).toBe(DEFAULT_AUTO_BATCH_CAP);
    expect(clampBatchCap(Number.POSITIVE_INFINITY)).toBe(DEFAULT_AUTO_BATCH_CAP);
  });
});

describe('项目级授权与上限记忆', () => {
  it('未授权默认 false，授权后只对该项目生效', () => {
    expect(readAutoExportGranted('p1')).toBe(false);
    writeAutoExportGranted('p1');
    expect(readAutoExportGranted('p1')).toBe(true);
    expect(readAutoExportGranted('p2')).toBe(false);
  });

  it('空项目 id 不读不写，不抛错', () => {
    expect(readAutoExportGranted('')).toBe(false);
    expect(readBatchCap('')).toBe(DEFAULT_AUTO_BATCH_CAP);
    writeAutoExportGranted('');
    expect(window.localStorage.length).toBe(0);
  });

  it('上限按项目隔离并在写入时收敛', () => {
    expect(readBatchCap('p1')).toBe(DEFAULT_AUTO_BATCH_CAP);
    expect(writeBatchCap('p1', 99)).toBe(MAX_AUTO_BATCH_CAP);
    expect(readBatchCap('p1')).toBe(MAX_AUTO_BATCH_CAP);
    expect(readBatchCap('p2')).toBe(DEFAULT_AUTO_BATCH_CAP);
  });

  it('存储损坏值时回落默认而不是 NaN', () => {
    window.localStorage.setItem('dramaclip.auto-export.cap.p1', 'not-a-number');
    expect(readBatchCap('p1')).toBe(DEFAULT_AUTO_BATCH_CAP);
  });
});
