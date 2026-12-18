/** 工具箱三个工具共用的纯函数与文件动作：来源名、容量/时间格式、SRT 另存。 */
import { mediaUrl, saveTextFile } from '../../services/client';

/** 一次提取/转写/合成完成后留在本页的产物记录（仅本次会话；跨会话历史待 tools.list）。 */
export type ToolArtifactKind = 'video' | 'audio' | 'tts';

export interface ToolArtifact {
  readonly id: string;
  readonly kind: ToolArtifactKind;
  /** 来源文件名（视频/音频）或合成稿名。 */
  readonly sourceName: string;
  /** mono 副信息：字数/行数/时长或音色名。 */
  readonly meta: string;
  /** 提取/转写全文，可再次送配音。 */
  readonly text?: string;
  readonly srtPath?: string;
  /** 合成音频的本机路径，可播放/在文件夹中定位。 */
  readonly audioPath?: string;
  readonly createdAt: number;
}

/** 从本机路径取文件名，兼容 Windows 反斜杠与 URL 正斜杠。 */
export function baseNameOf(path: string): string {
  const base = path.replaceAll('\\', '/').split('/').pop();
  return base !== undefined && base !== '' ? base : path;
}

/** 去掉扩展名作为 SRT/文本另存的默认文件名主干。 */
export function stemOf(path: string): string {
  const base = baseNameOf(path);
  const dot = base.lastIndexOf('.');
  return dot > 0 ? base.slice(0, dot) : base;
}

export function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'] as const;
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const label = units[unit] ?? 'B';
  const shown = value >= 100 || unit === 0 ? String(Math.round(value)) : value.toFixed(1);
  return `${shown} ${label}`;
}

/** 当天内只显示 HH:mm；更早显示 MM-DD HH:mm。 */
export function formatClock(ms: number): string {
  const date = new Date(ms);
  const pad = (n: number): string => String(n).padStart(2, '0');
  const hm = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  const now = new Date();
  if (date.toDateString() === now.toDateString()) return hm;
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${hm}`;
}

/** 拉取后端产物 SRT 并弹原生保存框；用户取消返回 false，读盘/写盘失败抛错由调用方提示。 */
export async function saveSrtFile(srtPath: string, defaultStem: string): Promise<boolean> {
  const response = await fetch(mediaUrl(srtPath));
  if (!response.ok) throw new Error(`SRT 读取失败（${String(response.status)}）`);
  const content = await response.text();
  const saved = await saveTextFile(`${defaultStem}.srt`, content);
  return saved !== null;
}
