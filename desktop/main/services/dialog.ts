/** 原生对话框（docs/desktop/00 §7）。取消返回 null，与"失败"区分。 */
import { dialog, type BaseWindow } from 'electron';

const VIDEO_FILTERS = [
  { name: '视频文件', extensions: ['mp4', 'mov', 'avi', 'mkv', 'wmv', 'webm', 'flv'] },
  { name: '全部文件', extensions: ['*'] },
];

const AUDIO_FILTERS = [
  { name: '音频文件', extensions: ['wav', 'mp3', 'flac', 'ogg', 'm4a'] },
  { name: '全部文件', extensions: ['*'] },
];

const TEXT_FILTERS = [{ name: '文本文件', extensions: ['srt', 'txt', 'lrc'] }];

const JSON_FILTERS = [{ name: 'JSON 文件', extensions: ['json'] }];

export function pickAudioFile(window: BaseWindow | null): Promise<string | null> {
  const options = { properties: ['openFile' as const], filters: AUDIO_FILTERS };
  const result = window === null ? dialog.showOpenDialogSync(options) : dialog.showOpenDialogSync(window, options);
  return Promise.resolve(result?.[0] ?? null);
}

/** 多选音频文件（BGM 批量导入）；取消返回空数组，与单选的 null 区分。 */
export function pickAudioFiles(window: BaseWindow | null): Promise<string[]> {
  const options = {
    properties: ['openFile' as const, 'multiSelections' as const],
    filters: AUDIO_FILTERS,
  };
  const result = window === null ? dialog.showOpenDialogSync(options) : dialog.showOpenDialogSync(window, options);
  return Promise.resolve(result ?? []);
}

export function pickFolder(window: BaseWindow | null): Promise<string | null> {
  const result =
    window === null
      ? dialog.showOpenDialogSync({ properties: ['openDirectory'] })
      : dialog.showOpenDialogSync(window, { properties: ['openDirectory'] });
  return Promise.resolve(result?.[0] ?? null);
}

export function pickVideoFile(window: BaseWindow | null): Promise<string | null> {
  const options = { properties: ['openFile' as const], filters: VIDEO_FILTERS };
  const result = window === null ? dialog.showOpenDialogSync(options) : dialog.showOpenDialogSync(window, options);
  return Promise.resolve(result?.[0] ?? null);
}

/** 保存文本内容：弹保存框（默认文件名），落盘返回保存路径；取消返回 null。 */
export function saveTextFile(
  window: BaseWindow | null,
  defaultName: string,
  content: string,
): Promise<string | null> {
  const options = { defaultPath: defaultName, filters: TEXT_FILTERS };
  const result = window === null ? dialog.showSaveDialogSync(options) : dialog.showSaveDialogSync(window, options);
  if (!result) {
    return Promise.resolve(null);
  }
  return import('node:fs/promises')
    .then((fs) => fs.writeFile(result, content, 'utf8'))
    .then(() => result);
}

/** 保存 JSON 备份：过滤器固定 .json，避免保存框给文本过滤器追加 .txt。 */
export function saveJsonFile(
  window: BaseWindow | null,
  defaultName: string,
  content: string,
): Promise<string | null> {
  const options = { defaultPath: defaultName, filters: JSON_FILTERS };
  const result = window === null ? dialog.showSaveDialogSync(options) : dialog.showSaveDialogSync(window, options);
  if (!result) {
    return Promise.resolve(null);
  }
  return import('node:fs/promises')
    .then((fs) => fs.writeFile(result, content, 'utf8'))
    .then(() => result);
}

/** 选择并读取 JSON 文件（设置备份导入）；用户取消为 null，读盘/编码错误向上抛。 */
export async function pickJsonFile(
  window: BaseWindow | null,
): Promise<{ path: string; content: string } | null> {
  const options = { properties: ['openFile' as const], filters: JSON_FILTERS };
  const result = window === null ? dialog.showOpenDialogSync(options) : dialog.showOpenDialogSync(window, options);
  const filePath = result?.[0];
  if (!filePath) return null;
  const fs = await import('node:fs/promises');
  const content = await fs.readFile(filePath, 'utf8');
  return { path: filePath, content };
}
