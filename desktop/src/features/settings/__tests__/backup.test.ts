// @vitest-environment node
import { describe, expect, it } from 'vitest';
import { BACKUP_KIND, backupFileName, buildBackupJson, parseBackupJson } from '../backup';

describe('设置备份文件', () => {
  it('导出再解析：值原样保留，文件带类型与导出时间', () => {
    const json = buildBackupJson({ 'export.encoder': 'auto', 'subtitle.burn': '1' }, new Date('2026-12-17T10:00:00Z'));
    const file = JSON.parse(json) as Record<string, unknown>;
    expect(file.kind).toBe(BACKUP_KIND);
    expect(file.app).toBe('dramaclip');
    expect(typeof file.exported_at).toBe('string');
    expect(parseBackupJson(json)).toEqual({
      'export.encoder': 'auto',
      'subtitle.burn': '1',
    });
  });

  it('数字/布尔值归一为字符串（服务端 settings.update 只收字符串映射）', () => {
    const text = JSON.stringify({
      kind: BACKUP_KIND,
      values: { 'hardware.max_parallel_jobs': 3, 'subtitle.burn': true },
    });
    expect(parseBackupJson(text)).toEqual({
      'hardware.max_parallel_jobs': '3',
      'subtitle.burn': 'true',
    });
  });

  it('文件名是合法本地时间戳且无冒号', () => {
    expect(backupFileName(new Date(2026, 11, 17, 18, 30))).toBe(
      'dramaclip-settings-20261217-1830.json',
    );
  });

  it('拒绝：非法 JSON', () => {
    expect(() => parseBackupJson('{not json')).toThrow(/合法 JSON/);
  });

  it('拒绝：values 不是对象', () => {
    expect(() => parseBackupJson(JSON.stringify({ kind: BACKUP_KIND, values: [] }))).toThrow(
      /values/,
    );
  });

  it('拒绝：类型不符的备份 kind', () => {
    expect(() =>
      parseBackupJson(JSON.stringify({ kind: 'something-else', values: { a: 'b' } })),
    ).toThrow(/无法识别/);
  });

  it('拒绝：嵌套对象值（避免把整段结构误当标量设置提交）', () => {
    expect(() =>
      parseBackupJson(JSON.stringify({ kind: BACKUP_KIND, values: { a: { b: 1 } } })),
    ).toThrow(/不是文本/);
  });

  it('拒绝：空 values', () => {
    expect(() => parseBackupJson(JSON.stringify({ kind: BACKUP_KIND, values: {} }))).toThrow(
      /没有可导入/,
    );
  });
});
