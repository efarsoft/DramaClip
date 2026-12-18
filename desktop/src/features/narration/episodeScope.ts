/** 规划页取材范围的纯逻辑：全部 / 前 N 集 / 最近 N 集 / 集号区间 / 手动勾选。
 *
 * 这里的选集只决定本次规划的素材池，不复用分析页“要转写哪些集”的勾选状态。
 * 所有规则都以已完成分析的集为候选，并按项目集号排序输出，避免前端勾选顺序
 * 影响时间轴和连续集判断。
 */
import type { Episode } from '@dramaclip/protocol';

export type EpisodeScopeType = 'all' | 'first' | 'last' | 'range' | 'manual';

export interface EpisodeScope {
  readonly type: EpisodeScopeType;
  readonly count?: number;
  readonly start?: number;
  readonly end?: number;
  readonly ids?: readonly string[];
}

export const ALL_EPISODE_SCOPE: EpisodeScope = { type: 'all' };

export function doneEpisodes(episodes: readonly Episode[]): Episode[] {
  return episodes
    .filter((episode) => episode.status === 'done')
    .sort((left, right) => left.episode_number - right.episode_number);
}

function clampCount(value: number | undefined, max: number): number {
  if (typeof value !== 'number' || !Number.isFinite(value) || value <= 0) return 0;
  return Math.min(Math.floor(value), max);
}

/** 把范围解析成实际 episode id；条件不完整或没有匹配集时返回空数组。 */
export function episodeIdsForScope(
  episodes: readonly Episode[],
  scope: EpisodeScope,
): string[] {
  const done = doneEpisodes(episodes);
  if (scope.type === 'all') return done.map((episode) => episode.id);

  if (scope.type === 'first') {
    return done.slice(0, clampCount(scope.count, done.length)).map((episode) => episode.id);
  }

  if (scope.type === 'last') {
    return done
      .slice(Math.max(0, done.length - clampCount(scope.count, done.length)))
      .map((episode) => episode.id);
  }

  if (scope.type === 'range') {
    const start = scope.start;
    const end = scope.end;
    if (
      start === undefined
      || end === undefined
      || !Number.isInteger(start)
      || !Number.isInteger(end)
      || start <= 0
      || end < start
    ) {
      return [];
    }
    return done
      .filter((episode) => episode.episode_number >= start && episode.episode_number <= end)
      .map((episode) => episode.id);
  }

  const selected = new Set(scope.ids ?? []);
  return done.filter((episode) => selected.has(episode.id)).map((episode) => episode.id);
}

/** 从批次里恢复的 ID 列表统一显示为手动范围；不猜测用户原先用的是哪种快捷规则。 */
export function scopeFromEpisodeIds(ids: readonly string[] | null | undefined): EpisodeScope {
  if (!ids || ids.length === 0) return ALL_EPISODE_SCOPE;
  return { type: 'manual', ids: [...ids] };
}

export function scopeProblem(
  episodes: readonly Episode[],
  scope: EpisodeScope,
): string {
  if (doneEpisodes(episodes).length === 0) return '还没有已完成分析的集';
  const ids = episodeIdsForScope(episodes, scope);
  if (ids.length === 0) {
    if (scope.type === 'first' || scope.type === 'last') return '集数需大于 0';
    if (scope.type === 'range') return '请输入有效区间，且结束集不小于开始集';
    if (scope.type === 'manual') return '请至少选择一集';
    return '当前范围没有可取材的已分析集';
  }
  return '';
}

export function scopeSummary(
  episodes: readonly Episode[],
  scope: EpisodeScope,
): string {
  const done = doneEpisodes(episodes);
  const ids = episodeIdsForScope(episodes, scope);
  if (scope.type === 'all') return `全部 ${String(done.length)} 集`;
  if (scope.type === 'first') return `前 ${String(scope.count ?? 0)} 集 · 实际匹配 ${String(ids.length)} 集`;
  if (scope.type === 'last') return `最近 ${String(scope.count ?? 0)} 集 · 实际匹配 ${String(ids.length)} 集`;
  if (scope.type === 'range') {
    return `第 ${String(scope.start ?? '?')}–${String(scope.end ?? '?')} 集 · 匹配 ${String(ids.length)} 集`;
  }
  return `手动选择 ${String(ids.length)} 集`;
}

/** 长剧情依赖连续集；检测集号断点，供界面软提示，不替代后端模式审查。 */
export function hasEpisodeGap(episodes: readonly Episode[], ids: readonly string[]): boolean {
  const selected = new Set(ids);
  const numbers = doneEpisodes(episodes)
    .filter((episode) => selected.has(episode.id))
    .map((episode) => episode.episode_number);
  return numbers.some((number, index) => {
    if (index === 0) return false;
    const previous = numbers[index - 1];
    return previous !== undefined && number !== previous + 1;
  });
}
