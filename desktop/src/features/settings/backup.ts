/** 设置备份文件格式与解析（纯函数，便于单测）。
 *
 * 备份只含 settings.get 的出参：密钥类在出参层已是掩码，因此备份文件天然不含明文
 * API Key/Token；掩码在导入时被服务端识别为「保持原值」，同机恢复不丢密钥，换机则
 * 需要在引擎页重新填写。这是刻意的安全边界，不提供「导出明文密钥」。
 */
import type { SettingsMap } from './sections';

export const BACKUP_KIND = 'dramaclip-settings-backup';
export const BACKUP_VERSION = 1;

export interface SettingsBackupFile {
  readonly app: 'dramaclip';
  readonly kind: typeof BACKUP_KIND;
  readonly version: number;
  readonly exported_at: string;
  readonly values: SettingsMap;
}

export function buildBackupJson(values: SettingsMap, now: Date = new Date()): string {
  const payload: SettingsBackupFile = {
    app: 'dramaclip',
    kind: BACKUP_KIND,
    version: BACKUP_VERSION,
    exported_at: now.toISOString(),
    values,
  };
  return JSON.stringify(payload, null, 2);
}

/** 生成默认文件名时间戳：dramaclip-settings-20261217-1830.json（本地时间，无冒号）。 */
export function backupFileName(now: Date = new Date()): string {
  const pad = (n: number): string => String(n).padStart(2, '0');
  const stamp =
    `${String(now.getFullYear())}${pad(now.getMonth() + 1)}${pad(now.getDate())}` +
    `-${pad(now.getHours())}${pad(now.getMinutes())}`;
  return `dramaclip-settings-${stamp}.json`;
}

/** 解析并校验备份文本；任何形状不对都抛带中文原因的 Error，调用方直接上屏。 */
export function parseBackupJson(text: string): SettingsMap {
  let raw: unknown;
  try {
    raw = JSON.parse(text);
  } catch {
    throw new Error('文件不是合法 JSON，请选择本应用导出的设置备份文件');
  }
  if (typeof raw !== 'object' || raw === null) {
    throw new Error('备份内容结构不正确：缺少设置对象');
  }
  const file = raw as Record<string, unknown>;
  if (file.kind !== undefined && file.kind !== BACKUP_KIND) {
    const kindText = typeof file.kind === 'string' ? file.kind : '未知类型';
    throw new Error(`无法识别的备份类型：${kindText}`);
  }
  const valuesRaw = file.values;
  if (typeof valuesRaw !== 'object' || valuesRaw === null || Array.isArray(valuesRaw)) {
    throw new Error('备份内容结构不正确：缺少 values 键值对象');
  }
  const values: SettingsMap = {};
  for (const [key, value] of Object.entries(valuesRaw as Record<string, unknown>)) {
    if (typeof key !== 'string' || key.trim() === '') continue;
    if (typeof value === 'string') {
      values[key] = value;
    } else if (typeof value === 'number' || typeof value === 'boolean') {
      values[key] = String(value);
    } else {
      throw new Error(`设置项 ${key} 的值不是文本/数字/开关，已停止导入`);
    }
  }
  if (Object.keys(values).length === 0) {
    throw new Error('备份中没有可导入的设置项');
  }
  return values;
}
