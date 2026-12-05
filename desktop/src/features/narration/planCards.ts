/**
 * 方案卡只读判据（规格 §4.3）。
 *
 * K 条方案卡是用户判断「K 条是不是 K 个不同卖点」的唯一依据，
 * 所以这里宁可把空值、零值、缺失字段各写清楚一次，
 * 也不要让界面把「重叠 0%」显示成空白、把缺失角度名显示成 undefined。
 */
import type { NarrationPlan } from '@dramaclip/protocol';
import {
  isRecord,
  isUnknownArray,
  narrationTextsOf,
  planDataRecord,
  promoTaskOf,
} from './planDataSafe';

/** 钩子首句在卡片里最多占这么多字——卡片一行放不下一整段独白。 */
export const HOOK_MAX = 40;
const SENTENCE_ENDS = /[。！？!?…]/;

/**
 * 叙事母题 id → 人读名（徽标用）。真源在 service 的 story_arc.py 十二张卡；
 * 这里只抄名字，加卡改卡时同步这一张表（名字错了只是徽标难看，不伤逻辑）。
 */
const ARC_NAMES: Readonly<Record<string, string>> = {
  glory_first: '先扬后揭',
  underdog: '蓄力爆发',
  folk_tale: '顺叙反转',
  cold_open_loop: '爆点回环',
  revenge_ledger: '复仇清算',
  masked_identity: '马甲揭晓',
  ticking_clock: '逼近死线',
  debt_of_love: '情感亏欠',
  onion_truth: '层层揭皮',
  rebirth_foreknowledge: '重生先知',
  fake_turns_real: '假戏成真',
  regret_hell: '追悔莫及',
};

/** 一剧三版的叙事任务 id → 人读名（徽标用）；旧库空串不渲染。 */
const PROMO_TASK_NAMES: Readonly<Record<string, string>> = {
  pull_new: '拉新',
  follow_next: '追更',
  retain: '留存',
};

/** 母题徽标文案；角度没带母题（旧库行/桩环境）为空串，界面不渲染徽标。 */
export function arcName(plan: NarrationPlan): string {
  const arc = planDataRecord(plan.plan_data).arc;
  return typeof arc === 'string' ? ARC_NAMES[arc] ?? '' : '';
}

/** 叙事任务徽标文案；旧库/未指定任务为空串。 */
export function promoTaskName(plan: NarrationPlan): string {
  return PROMO_TASK_NAMES[promoTaskOf(plan.plan_data)] ?? '';
}

export interface PlanCardView {
  readonly planId: string;
  readonly mode: string;
  /** 角度名；无解说的模式为空串。 */
  readonly angle: string;
  /** 模型自选这条角度的理由。 */
  readonly reason: string;
  /** 叙事母题人读名（徽标）；角度没带母题为空串，界面不渲染。 */
  readonly arc: string;
  /** 一剧三版叙事任务人读名（徽标）；旧库/未指定为空串。 */
  readonly task: string;
  /** 声口种子中文名（徽标）；种子关/旧库行为空串，界面不渲染。 */
  readonly seed: string;
  /** 「取材 N 集」。 */
  readonly episodes: string;
  /** 钩子首句；原声模式为空串，界面据此不渲染这一行。 */
  readonly hook: string;
  /** 「取材重叠 NN%」；组内首条为「组内首条」。 */
  readonly overlap: string;
  /** 「剧本丢弃 N 段」；0 段或非编剧链为空串，界面不占行。 */
  readonly dropped: string;
  /** 「关系 A→B｜证据 X」：选题期资产层的卡片预览；旧库无此字段为空串。 */
  readonly assets: string;
  /** 过了转化门禁才能勾选出片。 */
  readonly pickable: boolean;
  /** 不能出片时的原因；可出片为空串。 */
  readonly gate: string;
}

export function planCardView(plan: NarrationPlan): PlanCardView {
  const data = planDataRecord(plan.plan_data);
  const blockReason = typeof plan.block_reason === 'string' ? plan.block_reason.trim() : '';
  const episodeIds = isUnknownArray(plan.episode_ids)
    ? plan.episode_ids.filter((id): id is string => typeof id === 'string')
    : [];
  return {
    planId: plan.id,
    mode: plan.narration_mode,
    angle: plan.angle ?? '',
    reason: plan.angle_reason ?? '',
    arc: arcName(plan),
    task: promoTaskName(plan),
    seed: typeof data.style_seed === 'string' ? data.style_seed : '',
    episodes: `取材 ${String(episodeIds.length)} 集`,
    hook: hookLine(plan),
    overlap: overlapText(plan.overlap_max),
    dropped: droppedText(data.dropped_segments),
    assets: assetLine(plan),
    pickable: plan.status === 'ready' && blockReason === '',
    gate: blockReason !== '' ? blockReason : (plan.status === 'ready' ? '' : '过不了转化门禁，不能出片'),
  };
}

/** 首段文案的首句（卖点预览）；PlanQueue 完成行复用，不各抄一份截断规则。 */
export function hookLine(plan: NarrationPlan): string {
  const first = narrationTextsOf(plan.plan_data)[0]?.text.trim() ?? '';
  if (first === '') return '';
  const end = first.search(SENTENCE_ENDS);
  if (end >= 0 && end < HOOK_MAX) return first.slice(0, end + 1);
  return `${first.slice(0, HOOK_MAX)}…`;
}

/** `null`/`undefined` = 没有兄弟可比；`0` = 一点没重——两者是两句话，不能合并。 */
function overlapText(ratio: number | null | undefined): string {
  if (ratio === null || ratio === undefined) return '组内首条';
  return `取材重叠 ${String(Math.round(ratio * 100))}%`;
}

/** 清洗层丢了几段必须说出口：不说，方案看起来就像天生只有这么长。 */
function droppedText(count: unknown): string {
  if (typeof count !== 'number' || !count || count <= 0) return '';
  return `剧本丢弃 ${String(count)} 段`;
}

/** 关系账 + 证据道具的卡片预览：只取第一条，多了报总数，不让卡片变成资产清单。
 *  旧库方案没有新字段时整行为空串，界面不占位置。 */
function assetLine(plan: NarrationPlan): string {
  const spine = planDataRecord(plan.plan_data).spine;
  if (!isRecord(spine)) return '';
  const parts: string[] = [];
  const relationships = isUnknownArray(spine.relationships) ? spine.relationships : [];
  const firstRelation = relationships[0];
  if (
    isRecord(firstRelation)
    && typeof firstRelation.source === 'string'
    && typeof firstRelation.target === 'string'
    && typeof firstRelation.relation === 'string'
  ) {
    parts.push(
      `关系 ${firstRelation.source}→${firstRelation.target}（${firstRelation.relation}）` +
        (relationships.length > 1 ? ` 等${String(relationships.length)}条` : ''),
    );
  }
  const props = isUnknownArray(spine.evidence_props) ? spine.evidence_props : [];
  const firstProp = props[0];
  if (isRecord(firstProp) && typeof firstProp.name === 'string') {
    const status = typeof firstProp.status === 'string' ? firstProp.status : '';
    parts.push(`证据 ${firstProp.name}${status ? `·${status}` : ''}`);
  }
  return parts.join('｜');
}

/** 每模式默认推荐：前两个可出片方案（列表已按评分降序——有分即分数最高的两条）。
 *  同模式全不可出片则该模式不推荐，不硬点。 */
export function recommendedIds(plans: NarrationPlan[]): string[] {
  const best = new Map<string, NarrationPlan[]>();
  for (const plan of plans) {
    if (!planCardView(plan).pickable) continue;
    const list = best.get(plan.narration_mode) ?? [];
    if (list.length < 2) best.set(plan.narration_mode, [...list, plan]);
  }
  return [...best.values()].flatMap((list) => list.map((plan) => plan.id));
}
