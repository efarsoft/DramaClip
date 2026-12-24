/**
 * 自动规划模式在全局设置里以逗号分隔字符串存储（`autopilot.default_plan_modes`）。
 * 设置页多选控件与后端 enroll 解析共用同一口径：兼容中文逗号、去空白、保序去重。
 */

/** 把设置里的逗号串解析为模式 id 数组；空串/脏分隔返回空数组。 */
export function parseModeCsv(raw: string | undefined | null): string[] {
  if (typeof raw !== 'string' || raw.trim() === '') return [];
  const modes: string[] = [];
  for (const item of raw.replace(/，/g, ',').split(',')) {
    const mode = item.trim();
    if (mode !== '' && !modes.includes(mode)) modes.push(mode);
  }
  return modes;
}

/** 多选数组写回为设置字符串；过滤空白项。 */
export function joinModeCsv(modes: readonly string[]): string {
  return modes
    .map((mode) => mode.trim())
    .filter((mode) => mode !== '')
    .join(',');
}
