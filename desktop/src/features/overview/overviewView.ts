/** 概览五块的派生（纯函数，可单测）：句子只在这里长，组件不自己拼文案。
 *
 * 三条口径写在代码里，免得下次又各说各的：
 * ① 关键人物取开口时长前 5 名——不是「出场最多」，也不是「名字好听」；
 * ② 缺口至多 3 条，且**不是**一个独立块（方案 §13.3：缺口是「进度与缺口」里的一行）；
 * ③ 下一步只给一个动作，按 §13.3 的优先级——给两个选项等于没给。
 */
import type {
  ExportJob,
  NarrationPlan,
  OverviewNarrative,
  OverviewNextStep,
  OverviewStepKind,
  ProjectOverview,
  StoryCharacter,
} from '@dramaclip/protocol';
import { dramaFocusPath, dramaReviewPath } from '../../app/routes';
import { MODE_INFO } from '../../components/modeMeta';
import { isRecord, isUnknownArray, planDataRecord } from '../narration/planDataSafe';

export const CAST_LIMIT = 5;
export const GAP_LIMIT = 3;

/** 开口时长前 5 人（`seconds` 是骨架层统计的说话秒数，不是集数）。 */
export function topCast(
  characters: readonly StoryCharacter[] | undefined | null,
): StoryCharacter[] {
  return [...(characters ?? [])].sort((a, b) => b.seconds - a.seconds).slice(0, CAST_LIMIT);
}

/** 人物副位：认得的说「N 集有戏」，代称必须写「未命名」——别让人以为已经认全了。 */
export function castMeta(character: StoryCharacter): string {
  const episodes = character.episodes.length;
  return character.named ? `${String(episodes)} 集有戏` : `未命名 · ${String(episodes)} 集`;
}

/** 全量人物里还只有集内代称、没落到真名的数量（不受关键人物前 5 截断影响）。
 *  概览据此决定跨集命名入口是强提示还是普通入口。 */
export function unnamedCharacterCount(
  characters: readonly StoryCharacter[] | undefined | null,
): number {
  return (characters ?? []).filter((character) => !character.named).length;
}

export function progressLine(overview: ProjectOverview): string {
  return `已分析 ${String(overview.project.analyzed_count ?? overview.analyzed_numbers.length)}/${String(overview.project.episode_count)} 集`;
}

/** 缺口的一条：文字 + 状态档（G2 起由 `StatusChip` 上色，判断仍只在这里一处）。 */
export interface GapItem {
  readonly text: string;
  readonly tone: 'warning' | 'error';
}

/** 缺口行（至多 3 条）：只写「拦着下一步」的事，过期与失败各占一行。
 *
 *  tone 只有两档：失败/没生成 = error（这步坏了），欠账/过期 = warning（东西旧了但还能用）。
 *  不上 success：缺口列表里出现绿勾只会让人以为「这条修好了」。
 */
export function gapItems(overview: ProjectOverview): GapItem[] {
  const gaps: GapItem[] = [];
  const pending = overview.pending_episodes;
  if (pending.length > 0) {
    const head = pending.slice(0, 4).map(String).join('、');
    gaps.push({
      text: `还有 ${String(pending.length)} 集没分析：第 ${head} 集${pending.length > 4 ? ' 等' : ''}`,
      tone: 'warning',
    });
  }
  if (overview.bible?.stale === true) {
    gaps.push({ text: '剧集档案已过期：分析变过，人物与爆点可能对不上', tone: 'warning' });
  }
  const narrative = overview.narrative;
  if (narrative.state === 'failed') {
    gaps.push({ text: `梗概没生成：${narrative.failure ?? '原因没留下'}`, tone: 'error' });
  } else if (narrative.stale === true) {
    gaps.push({ text: '梗概依据的是旧分析，重新生成才追得上', tone: 'warning' });
  }
  return gaps.slice(0, GAP_LIMIT);
}

/** 只要文字的老出口（表格式排版、测试断言用它；tone 由 `gapItems` 单点决定）。 */
export function gapLines(overview: ProjectOverview): string[] {
  return gapItems(overview).map((gap) => gap.text);
}

/** 梗概块的三态文案：ready 才有正文，其余三态各说下一步。 */
export function narrativeView(narrative: OverviewNarrative): {
  readonly text: string;
  readonly basis: string;
  readonly actionLabel: string | null;
} {
  const basis =
    narrative.basis_episodes.length > 0
      ? `依据：已分析第 ${narrative.basis_episodes.join('、')} 集`
      : '';
  switch (narrative.state) {
    case 'unavailable':
      return { text: '还没生成：先到「引擎」页配好文本模型', basis: '', actionLabel: null };
    case 'empty':
      return { text: '还没有梗概：点一下用已分析的集写一句', basis: '', actionLabel: '生成梗概' };
    case 'failed':
      return {
        text: narrative.failure ?? '上次没生成出来',
        basis: '',
        actionLabel: '重试',
      };
    default:
      return {
        text: narrative.logline ?? narrative.throughline ?? '',
        basis,
        actionLabel: '重新生成',
      };
  }
}

/** 题材：**第 1 集**的口径（与选题注入的 `_genre` 同一口位），没判定就直说。 */
export function genreView(overview: ProjectOverview): {
  readonly text: string;
  readonly hint: string;
} {
  if (overview.genre === null || overview.genre === '') {
    return { text: '未判定', hint: '第 1 集分析后才有题材，不拿别的集顶替' };
  }
  return { text: overview.genre, hint: '已影响选题的重点与模式推荐' };
}

/** 下一步按钮落到哪一段：与阶段条同一套词，不新开路由。 */
export function stepPath(projectId: string, step: OverviewNextStep): string {
  const map: Readonly<Record<OverviewStepKind, string>> = {
    intake: 'intake',
    analysis: 'analysis',
    planning: 'planning',
    export: 'export',
  };
  return dramaFocusPath(projectId, map[step.kind]);
}

/** 「去加素材」在素材分析 Tab 内处理；五段式改造后由壳切 Tab，不再依赖概览页内锚点。 */
export function stepIsOnPage(step: OverviewNextStep): boolean {
  return step.kind === 'intake';
}

export interface OverviewAction {
  readonly label: string;
  readonly path: string;
}

/** 旧阶段账本的 export 动作在新 IA 中落到「审查方案」：生成成片前先选方案。 */
export function overviewPrimaryAction(projectId: string, step: OverviewNextStep): OverviewAction {
  if (step.kind === 'export') {
    return { label: '审查方案', path: dramaReviewPath(projectId) };
  }
  return { label: step.label, path: stepPath(projectId, step) };
}

export function readyPlanCount(plans: readonly NarrationPlan[] | null): number | null {
  if (plans === null) return null;
  return plans.filter((plan) => plan.status === 'ready').length;
}

export function completedExportCount(exports: readonly ExportJob[] | null): number | null {
  if (exports === null) return null;
  return exports.filter((job) => job.status === 'completed').length;
}

export function recentPlans(plans: readonly NarrationPlan[] | null, limit = 4): NarrationPlan[] {
  if (plans === null) return [];
  return [...plans]
    .sort((a, b) => b.created_at - a.created_at)
    .slice(0, limit);
}

export function planModeLabel(plan: NarrationPlan): string {
  return MODE_INFO.find((item) => item.mode === plan.narration_mode)?.label ?? plan.narration_mode;
}

export function planStatusText(status: NarrationPlan['status']): string {
  switch (status) {
    case 'ready':
      return '可审查';
    case 'draft':
      return '草稿';
    case 'running':
      return '生成中';
    case 'failed':
      return '未生成成功';
    default:
      return status;
  }
}

export function planSummary(plan: NarrationPlan): string {
  const episodeCount = plan.episode_ids.length;
  const source = episodeCount > 0 ? `取材 ${String(episodeCount)} 集` : '取材范围待恢复';
  return `${source} · ${planStatusText(plan.status)}`;
}

/** 概览「故事档案·故事线」一条：只读聚合自纯原片方案的 plan_data.storyline（不调 LLM）。 */
export interface StorylineItem {
  readonly key: string;
  readonly name: string;
  /** 线内取场集号（升序）；旧行无 windows 时退化为拍点集号。 */
  readonly episodes: readonly number[];
  readonly climax: string;
  readonly ending: string;
}

const STORYLINE_QUOTE_MAX = 18;

function clipStorylineQuote(value: unknown): string {
  if (typeof value !== 'string') return '';
  const text = value.trim();
  if (text === '') return '';
  return text.length > STORYLINE_QUOTE_MAX ? `${text.slice(0, STORYLINE_QUOTE_MAX)}…` : text;
}

/** 最近几条互异故事线（最新批次在前、同名同结尾只留一条、至多 limit 条）。 */
export function storylineItems(
  plans: readonly NarrationPlan[] | null,
  limit = 3,
): StorylineItem[] {
  if (plans === null) return [];
  const ordered = [...plans]
    .filter((plan) => plan.narration_mode === 'raw_clip')
    .sort((a, b) => b.created_at - a.created_at);
  const seen = new Set<string>();
  const items: StorylineItem[] = [];
  for (const plan of ordered) {
    const raw = planDataRecord(plan.plan_data).storyline;
    if (!isRecord(raw)) continue;
    const beats = isUnknownArray(raw.beats) ? raw.beats.filter(isRecord) : [];
    const windows = isUnknownArray(raw.windows) ? raw.windows.filter(isRecord) : [];
    const climax = isRecord(raw.climax) ? raw.climax : null;
    const ending = isRecord(raw.ending) ? raw.ending : null;
    const source = windows.length > 0 ? windows : [...beats, ...(climax !== null ? [climax] : []), ...(ending !== null ? [ending] : [])];
    const episodes = [
      ...new Set(
        source
          .map((item) => item.episode)
          .filter((episode): episode is number => typeof episode === 'number' && Number.isFinite(episode)),
      ),
    ].sort((a, b) => a - b);
    const climaxQuote = climax !== null ? clipStorylineQuote(climax.quote) : '';
    const endingQuote = ending !== null ? clipStorylineQuote(ending.quote) : '';
    if (episodes.length === 0 && climaxQuote === '' && endingQuote === '') continue;
    const name = (plan.angle ?? '').trim() || '未命名故事线';
    const key = `${name}|${endingQuote}`;
    if (seen.has(key)) continue;
    seen.add(key);
    items.push({ key, name, episodes, climax: climaxQuote, ending: endingQuote });
    if (items.length >= limit) break;
  }
  return items;
}

