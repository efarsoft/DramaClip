/** 批量改名的视图纯函数（0.2.8 F 线）：行、变更、影响文案，全在这里，组件只负责画。
 *
 * 一条纪律：**空草稿不算改名**。清空输入框是「我还没想好叫什么」，不是「删掉这个名字」——
 * 后者会把这集的人打回「角色A」，而用户看不见这件事已经发生。
 */
import type {
  SpeakerAliasEntry,
  SpeakerRenamePreview,
  SpeakerRenameRow,
} from '@dramaclip/protocol';

/** 一行编辑态：清单给事实（几集几句），草稿给意图（要叫什么）。 */
export interface AliasRow {
  readonly label: string;
  readonly episodes: number[];
  readonly sentences: number;
  /** 这些集现在叫的名字（空=还没人给过名字）。 */
  readonly current: string;
  readonly draft: string;
}

/** 清单 + 已存术语表 → 编辑行：草稿优先用表里的值，表里没有就沿用现有称呼。 */
export function rowsOf(
  inventory: readonly SpeakerAliasEntry[],
  aliases: Record<string, string>,
): AliasRow[] {
  return inventory.map((entry) => ({
    label: entry.label,
    episodes: [...entry.episodes],
    sentences: entry.sentences,
    current: entry.current_names.join('、'),
    draft: aliases[entry.label] ?? entry.current_names[0] ?? '',
  }));
}

/** 只交「真的改了」的那些：与现有称呼相同的草稿不进请求（避免无谓写库与误报覆盖）。 */
export function changesOf(rows: readonly AliasRow[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const row of rows) {
    const draft = row.draft.trim();
    if (draft === '') continue;
    if (draft === row.current) continue;
    out[row.label] = draft;
  }
  return out;
}

/** 「第 1、3 集 · 3 句」；一集都没有时说人话，不说 `0 集`。 */
export function reachText(row: Pick<SpeakerRenameRow, 'episodes' | 'sentences'>): string {
  if (row.episodes.length === 0) return '所有已分析集里都没出现，这条不会生效';
  return `第 ${row.episodes.join('、')} 集 · ${String(row.sentences)} 句`;
}

/** 预览总览一句话：改多少句、几条会覆盖旧名字。 */
export function summaryText(preview: SpeakerRenamePreview): string {
  const overrides = preview.rows.reduce((sum, row) => sum + row.overrides, 0);
  const parts = [`共 ${String(preview.total_sentences)} 句的称呼会变`];
  if (overrides > 0) parts.push(`其中 ${String(overrides)} 集本来就有名字，会被这次改名覆盖`);
  return `${parts.join('；')}。台词原文与字幕一个字都不动。`;
}

/** 要不要拦住「应用」：一条都没命中时服务端会报错，先在前端说清楚。 */
export function canApply(preview: SpeakerRenamePreview | null): boolean {
  return preview?.rows.some((row) => row.episodes.length > 0) ?? false;
}
