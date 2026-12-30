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

/** 一剧三版的交付物形态 id → 人读名（徽标用）；旧库空串不渲染。 */
const PROMO_TASK_NAMES: Readonly<Record<string, string>> = {
  pull_new: '投流切片',
  follow_next: '结尾钩子片',
  retain: '二创回顾',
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

/** 文案审查规则 id → 卡面人读名。真源在 service 的 copy_audit.py；这里只抄名字，
 *  新加规则时同步这张表（名字错了只是字难看，不伤判据——判据在服务端）。 */
const COPY_RULE_NAMES: Readonly<Record<string, string>> = {
  COPY_SENTENCE_LENGTH: '单句太长',
  COPY_NUMERALS_RESIDUE: '数字写法',
  COPY_CTA_NOT_STANDALONE: '导看动作没单独成句',
  COPY_COVER_ALL_IDS: '漏了槽位',
  COPY_NO_METANARRATIVE: '旁白自述',
  COPY_DOES_THE_JOB: '空槽',
  COPY_SPEAKER_RESOLVE: '声纹没换成人话',
};

/** 质量维度人读名（Q1~Q5）。 */
const QUALITY_DIMENSION_NAMES: Readonly<Record<string, string>> = {
  Q1: '开场钩子',
  Q2: '可懂完整',
  Q3: '有效增量',
  Q4: '声画叙事',
  Q5: '结尾节奏',
  overall: '综合评分',
};

/** 质量原因码 → 卡面人读名（真源在 service quality_gate.py）。 */
const QUALITY_REASON_NAMES: Readonly<Record<string, string>> = {
  quality_hook_failed: '开场钩子不足',
  quality_hook_untested: '开场钩子未测',
  quality_retell_failed: '复述未达标',
  quality_retell_untested: '复述未测',
  quality_increment_failed: '有效增量不足',
  quality_original_incomplete: '原声回合被切断',
  quality_ending_failed: '结尾没收住',
  quality_rhythm_stagnant: '节奏停滞',
  quality_long_intro_missing: '长剧情缺导语',
  quality_mode_structure: '模式结构不达标',
  quality_fabrication: '疑似编造',
  quality_score_low: '综合评分偏低',
  quality_score_unavailable: '评分服务暂不可用',
  MODE_ORDER_INVERTED: '顺序倒置',
  MODE_RAW_DIALOGUE_GAP: '原声对话断层',
  MODE_LONG_NO_CLOSING_HOOK: '长剧情缺集尾钩子',
};

const SCORE_UNAVAILABLE_REASON = 'quality_score_unavailable';

const UNTESTED_QUALITY_RULES = new Set([
  'quality_hook_untested',
  'quality_retell_untested',
  SCORE_UNAVAILABLE_REASON,
]);

export type QualityState = 'pass' | 'fail' | 'untested';

/** 三色分级：红=坏片（不能出片），橙=质量门未达标/未测，灰=只有劝告，ok=干净。 */
export type PlanGrade = 'blocked' | 'quality' | 'advisory' | 'ok';

export interface QualityIssueView {
  readonly id: string;
  readonly rule: string;
  readonly dimension: string;
  readonly dimensionLabel: string;
  readonly level: 'L1' | 'L2';
  readonly message: string;
  readonly fix: string;
  readonly evidence: readonly string[];
  readonly where: string;
}

export interface IncrementIssueView {
  readonly rule: string;
  readonly location: string;
  readonly evidence: string;
  readonly impact: string;
  readonly fix: string;
}

const DIALOGUE_DRIVEN_MODES = new Set(['dialogue_narration', 'dual_host_chat']);

export interface IncrementView {
  readonly status: 'ok' | 'warn' | 'fail' | 'untested' | 'none' | 'dialogue';
  readonly label: string;
  readonly thesis: string;
  readonly metricsLine: string;
  readonly issues: readonly IncrementIssueView[];
  readonly hints: readonly string[];
}

export interface CopyFindingView {
  /** 卡面短名（规则的人读名）。 */
  readonly rule: string;
  /** 出问题的槽位 id；空串=整条。 */
  readonly where: string;
  /** 服务端原话（含具体槽位与句子），进 title。 */
  readonly message: string;
  /** 可执行修法；空串=只有定位。 */
  readonly fix: string;
  readonly hard: boolean;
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
  /** 纯原片故事线卡面一行：`线内取场 第1/2/4集 · 爆点 第3集「…」· 停在第4集「…」`；旧库/非纯原片为空串。 */
  readonly storyline: string;
  /** 过了转化门禁才能勾选出片。 */
  readonly pickable: boolean;
  /** 不能出片时的原因；可出片为空串。 */
  readonly gate: string;
  /** 非阻断软提醒（开场偏短/违禁 CTA/缺导语）；不影响 pickable，仅卡面提示。 */
  readonly advisories: readonly string[];
  /** 服务端文案审查结论（copy_audit 落库快照）；空数组=通过或该行未跑审查。 */
  readonly copyFindings: readonly CopyFindingView[];
  /** warn 证据档留下的未接地/不足句数说明；空数组=无警告或旧库行。 */
  readonly evidenceWarnings: readonly string[];
  /** 规划期可播性预检等级：tight/infeasible 才渲染；''=宽裕/未评估（unknown）。 */
  readonly feasibilityLevel: 'tight' | 'infeasible' | '';
  /** 卡面短标签：「预估偏紧」「预计放不下」；空串不渲染。 */
  readonly feasibilityLabel: string;
  /** 预检明细（每槽估算/可用/缺口 + 服务端 note），进 title 与详情栏。 */
  readonly feasibilityDetail: string;
  /** 三色分级判据（卡面边框与标签同源）。 */
  readonly grade: PlanGrade;
  /** 质量门三态（服务端派生；旧行按 defects 兜底）。 */
  readonly qualityState: QualityState;
  /** 卡面质量标签：「质量未达标」「质检未测」；通过为空串。 */
  readonly qualityLabel: string;
  /** 质量行视图（L1 未达标 + L2 建议，含维度/证据/改法）。 */
  readonly qualityIssues: readonly QualityIssueView[];
  /** 质量门拦截但无 L0 硬伤：可走人工确认的强制导出。 */
  readonly forceable: boolean;
  /** 有效增量自检视图（旧方案/关闭档位为未检测）。 */
  readonly increment: IncrementView;
}

export function planCardView(plan: NarrationPlan): PlanCardView {
  const data = planDataRecord(plan.plan_data);
  const blockReason = typeof plan.block_reason === 'string' ? plan.block_reason.trim() : '';
  const episodeIds = isUnknownArray(plan.episode_ids)
    ? plan.episode_ids.filter((id): id is string => typeof id === 'string')
    : [];
  const advisories = advisoriesOf(plan);
  const copyFindings = copyFindingsOf(plan);
  const qualityIssues = qualityIssuesOf(plan);
  const qualityState = qualityStateOf(plan, qualityIssues);
  const qualityCodes = qualityReasonCodes(plan, qualityIssues);
  const scoreUnavailableOnly = qualityState === 'untested'
    && qualityCodes.length > 0
    && qualityCodes.every((code) => code === SCORE_UNAVAILABLE_REASON);
  const blocked = blockReason !== '' || (plan.status !== 'ready' && plan.status !== 'needs_review');
  const qualityHeld = !blocked
    && !scoreUnavailableOnly
    && (plan.status === 'needs_review' || qualityState !== 'pass');
  const qualityLabel = scoreUnavailableOnly
    ? '评分暂不可用'
    : qualityState === 'fail'
      ? '质量未达标'
      : qualityState === 'untested'
        ? '质检未测'
        : plan.status === 'needs_review' ? '质量待复核' : '';
  const reasonText = qualityReasonText(plan, qualityIssues);
  const gate = blockReason !== ''
    ? blockReason
    : blocked
      ? '过不了转化门禁，不能出片'
      : qualityHeld
        ? `${qualityLabel}${reasonText !== '' ? `（${reasonText}）` : ''}，可重掷或人工确认强制导出`
        : '';
  const grade: PlanGrade = blocked
    ? 'blocked'
    : qualityHeld
      ? 'quality'
      : advisories.length > 0 || copyFindings.length > 0 || qualityIssues.length > 0
        ? 'advisory'
        : 'ok';
  const feasibility = feasibilityOf(plan);
  const increment = incrementOf(plan);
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
    storyline: storylineLine(plan),
    pickable: !blocked && !qualityHeld,
    gate,
    advisories,
    copyFindings,
    evidenceWarnings: evidenceWarningsOf(data),
    feasibilityLevel: feasibility.level,
    feasibilityLabel: feasibility.label,
    feasibilityDetail: feasibility.detail,
    grade,
    qualityState,
    qualityLabel,
    qualityIssues,
    forceable: !blocked && qualityHeld,
    increment,
  };
}

function incrementOf(plan: NarrationPlan): IncrementView {
  const raw = plan.increment;
  if (raw === null || raw === undefined) {
    return {
      status: 'none',
      label: '有效增量 · 未检测',
      thesis: '',
      metricsLine: '',
      issues: [],
      hints: [],
    };
  }
  const status = raw.status === 'ok' || raw.status === 'warn' || raw.status === 'fail'
    ? raw.status
    : 'untested';
  const strictFailure = raw.level === 'strict' && status === 'fail';
  if (
    DIALOGUE_DRIVEN_MODES.has(plan.narration_mode)
    && !strictFailure
    && status !== 'ok'
  ) {
    return {
      status: 'dialogue',
      label: '对白驱动 · 旁白桥接模式',
      thesis: '',
      metricsLine: '',
      issues: [],
      hints: [],
    };
  }
  const label = status === 'ok'
    ? '有效增量 · 通过'
    : status === 'untested'
      ? '有效增量 · 未检测'
      : '有效增量 · 待加强';
  const m = raw.metrics;
  const metricsLine = m === undefined
    ? ''
    : [
      `增量句 ${String(m.increment_units ?? 0)}`,
      `占比 ${String(Math.round((m.increment_ratio ?? 0) * 100))}%`,
      `观点 ${String(m.viewpoint_clarity ?? 0)}/5`,
      `无依据外部事实 ${String(m.ungrounded_external_claims ?? 0)}`,
    ].join(' · ');
  const issueRows = raw.issues ?? [];
  const issues: IncrementIssueView[] = [];
  for (const item of issueRows) {
    if (!isRecord(item)) continue;
    issues.push({
      rule: typeof item.rule === 'string' ? item.rule : '增量建议',
      location: typeof item.location === 'string' ? item.location : '',
      evidence: typeof item.evidence === 'string' ? item.evidence : '',
      impact: typeof item.impact === 'string' ? item.impact : '',
      fix: typeof item.fix === 'string' ? item.fix : '',
    });
  }
  const hints = Array.isArray(raw.rewrite_hints)
    ? raw.rewrite_hints.filter((item): item is string => typeof item === 'string' && item.trim() !== '')
    : [];
  return {
    status,
    label,
    thesis: typeof raw.thesis === 'string' ? raw.thesis : '',
    metricsLine,
    issues,
    hints,
  };
}

function stringsOf(raw: unknown): string[] {
  if (!isUnknownArray(raw)) return [];
  return raw.filter((item): item is string => typeof item === 'string' && item.trim() !== '');
}

function qualityIssuesOf(plan: NarrationPlan): QualityIssueView[] {
  const defects = plan.defects;
  if (!isUnknownArray(defects)) return [];
  const rows: QualityIssueView[] = [];
  for (const item of defects) {
    if (!isRecord(item)) continue;
    if (item.target !== 'quality') continue;
    const id = typeof item.rule_id === 'string' ? item.rule_id : '';
    const dimension = typeof item.dimension === 'string' ? item.dimension : '';
    const evidence = stringsOf(item.evidence);
    rows.push({
      id,
      rule: QUALITY_REASON_NAMES[id] ?? (id !== '' ? id : '质量问题'),
      dimension,
      dimensionLabel: QUALITY_DIMENSION_NAMES[dimension] ?? '',
      level: item.quality_level === 'L2' ? 'L2' : 'L1',
      message: typeof item.message === 'string' ? item.message : '',
      fix: typeof item.fix_hint === 'string' ? item.fix_hint : '',
      evidence,
      where: typeof item.location === 'string' ? item.location : '',
    });
  }
  return rows;
}

function qualityStateOf(plan: NarrationPlan, issues: readonly QualityIssueView[]): QualityState {
  const raw = plan.quality_state;
  if (raw === 'pass' || raw === 'fail' || raw === 'untested') return raw;
  const l1 = issues.filter((issue) => issue.level === 'L1');
  if (l1.some((issue) => !UNTESTED_QUALITY_RULES.has(issue.id))) return 'fail';
  return l1.length > 0 ? 'untested' : 'pass';
}

function qualityReasonCodes(
  plan: NarrationPlan,
  issues: readonly QualityIssueView[],
): string[] {
  const raw = stringsOf(plan.quality_reasons);
  if (raw.length > 0) return raw;
  return issues.filter((issue) => issue.level === 'L1').map((issue) => issue.id).filter(Boolean);
}

function qualityReasonText(plan: NarrationPlan, issues: readonly QualityIssueView[]): string {
  return qualityReasonCodes(plan, issues)
    .map((code) => QUALITY_REASON_NAMES[code] ?? code)
    .join('、');
}

/** 规划期可播性预检（服务端 feasibility.precheck_plan）：只把 tight/infeasible 抬上卡面，
 *  ok/unknown/旧库行一律不渲染——这是纯计算提示，不是出片门禁。 */
function feasibilityOf(plan: NarrationPlan): {
  level: 'tight' | 'infeasible' | '';
  label: string;
  detail: string;
} {
  const raw: unknown = plan.feasibility;
  if (!isRecord(raw)) return { level: '', label: '', detail: '' };
  const status = raw.status;
  if (status !== 'tight' && status !== 'infeasible') {
    return { level: '', label: '', detail: '' };
  }
  const slots = isUnknownArray(raw.slots) ? raw.slots.filter(isRecord) : [];
  const lines = slots
    .filter((item) => item.verdict !== 'ok')
    .map((item) => {
      const slot = typeof item.slot === 'string' ? item.slot : '槽位';
      const reason = typeof item.reason === 'string' ? item.reason : '';
      const gap = typeof item.gap_s === 'number' && item.gap_s > 0 ? `（缺口 ${item.gap_s.toFixed(1)} 秒）` : '';
      return `${slot}：${reason}${gap}`;
    });
  const note = typeof raw.note === 'string' ? raw.note : '';
  return {
    level: status,
    label: status === 'infeasible' ? '预计放不下' : '预估偏紧',
    detail: [...lines, ...(note !== '' ? [note] : [])].join('\n'),
  };
}

/** 选题证据警告（宽松/仅警告档）：随 plan_data 落库的字符串数组，脏值/旧行归空。 */
function evidenceWarningsOf(data: ReturnType<typeof planDataRecord>): string[] {
  const raw = data.evidence_warnings;
  if (!isUnknownArray(raw)) return [];
  return raw.filter((item): item is string => typeof item === 'string' && item.trim() !== '');
}

/** 服务端门禁软提醒（advisories）：只打标，不参与 pickable/gate 判定。 */
function advisoriesOf(plan: NarrationPlan): string[] {
  const raw = plan.advisories;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is string => typeof item === 'string' && item.trim() !== '');
}

/** 服务端 copy 层审查结论 → 卡面几行字。
 *
 *  只取 `target === 'copy'`：script（剧本文档）与 mode（模式结构）的结论跟「这条文案
 *  念出来顺不顺」不是一件事，混进同一行会让「文案体检」变成大杂烩。
 *  判据只有一份（服务端 copy_audit）：旧库行的 defects 由服务端读时补算，这里不猜。
 */
function copyFindingsOf(plan: NarrationPlan): CopyFindingView[] {
  const defects = plan.defects;
  if (!isUnknownArray(defects)) return [];
  const rows: CopyFindingView[] = [];
  for (const item of defects) {
    if (!isRecord(item)) continue;
    if (item.target !== 'copy') continue;
    const ruleId = typeof item.rule_id === 'string' ? item.rule_id : '';
    rows.push({
      rule: COPY_RULE_NAMES[ruleId] ?? (ruleId !== '' ? ruleId : '文案问题'),
      where: typeof item.location === 'string' ? item.location : '',
      message: typeof item.message === 'string' ? item.message : '',
      fix: typeof item.fix_hint === 'string' ? item.fix_hint : '',
      hard: item.severity === 'hard',
    });
  }
  return rows;
}

/** 卡面一行：`单句太长（hook-2）`；没有槽位就只写规则名。 */
export function copyFindingLabel(finding: CopyFindingView): string {
  return finding.where === '' ? finding.rule : `${finding.rule}（${finding.where}）`;
}

/** 一条方案的文案体检结论（只看「过/不过」，不看具体哪句）。
 *
 *  批量出片前要知道「这几条里有几条念不通」，卡面本身各写一行太散，聚合口径必须
 *  和卡面同序：只看服务端结论（copy_audit.review_plan_copy）。前端不再自带判据，
 *  旧库行的 defects 由服务端读时补算。空文案不算问题——纯原片剪辑没有旁白，
 *  没有文案不是文案问题（服务端那边 narration_texts 为空时不报 copy 项）。
 */
export function copyVerdict(plan: NarrationPlan): 'clean' | 'issue' {
  return copyFindingsOf(plan).length > 0 ? 'issue' : 'clean';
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

/** 故事线引文摘录：卡面一行只放关键半句，完整引文留 title。 */
function quoteClip(value: unknown, max = 14): string {
  if (typeof value !== 'string') return '';
  const text = value.trim();
  if (text === '') return '';
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/** 纯原片故事线的卡面摘要（线内取场）：集号 + 爆点/结尾台词摘录；旧库缺 storyline 为空串。 */
function storylineLine(plan: NarrationPlan): string {
  const raw = planDataRecord(plan.plan_data).storyline;
  if (!isRecord(raw)) return '';
  const windows = isUnknownArray(raw.windows) ? raw.windows.filter(isRecord) : [];
  const beats = isUnknownArray(raw.beats) ? raw.beats.filter(isRecord) : [];
  const climax = isRecord(raw.climax) ? raw.climax : null;
  const ending = isRecord(raw.ending) ? raw.ending : null;
  const numbersOf = (items: readonly Record<string, unknown>[]): number[] =>
    items
      .map((item) => item.episode)
      .filter((episode): episode is number => typeof episode === 'number' && Number.isFinite(episode));
  const episodes = [
    ...new Set(
      numbersOf(windows.length > 0 ? windows : [...beats, ...(climax !== null ? [climax] : []), ...(ending !== null ? [ending] : [])]),
    ),
  ].sort((a, b) => a - b);
  const parts: string[] = [];
  if (episodes.length > 0) parts.push(`线内取场 第${episodes.join('/')}集`);
  if (climax !== null && typeof climax.quote === 'string') {
    parts.push(`爆点 第${String(climax.episode)}集「${quoteClip(climax.quote)}」`);
  }
  if (ending !== null && typeof ending.quote === 'string') {
    parts.push(`停在第${String(ending.episode)}集「${quoteClip(ending.quote)}」`);
  }
  return parts.join(' · ');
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

/**
 * 一键出样片的候选顺序：只放前端已能判定可勾选（ready 且无硬 block_reason）的
 * 方案，推荐项（每模式前两条）排在前面，其余按服务端批次顺序补后。
 *
 * 这里只做预选与排序，不是第二套准入：音色、逐段缺文案等依赖运行时上下文的
 * 拒绝仍由 export.quick_cut / 导出守卫最终裁决。
 */
export function quickCutCandidateIds(plans: readonly NarrationPlan[]): string[] {
  const pickable = plans.filter((plan) => planCardView(plan).pickable);
  const recommended = new Set(recommendedIds([...pickable]));
  return [
    ...pickable.filter((plan) => recommended.has(plan.id)),
    ...pickable.filter((plan) => !recommended.has(plan.id)),
  ].map((plan) => plan.id);
}

/** 一组（同一解说模式）方案及其批量选择口径。 */
export interface PlanModeGroup {
  readonly mode: string;
  readonly plans: NarrationPlan[];
  /** 组内可勾选（过门禁）的方案 id；坏方案/草稿不计入全选。 */
  readonly selectableIds: string[];
  /** 文案体检有结论项的条数（含不可出片时为 0 的兜底由调用方决定）。 */
  readonly issueCount: number;
}

/** 选择框三态：全选 / 半选 / 未选。候选为空时按未选处理，不显示成全选。 */
export type SelectionState = 'all' | 'some' | 'none';

export function selectionStateOf(
  selected: readonly string[],
  candidates: readonly string[],
): SelectionState {
  if (candidates.length === 0) return 'none';
  const chosen = new Set(selected);
  const pickedCount = candidates.filter((id) => chosen.has(id)).length;
  if (pickedCount === 0) return 'none';
  return pickedCount === candidates.length ? 'all' : 'some';
}

/**
 * 按解说模式分组，组顺序优先用模式表 order（服务端排序由调用方传入），
 * 未知/变体模式按本批首次出现顺序垫后；组内保持入参顺序（评分/时间倒序）。
 */
export function groupPlansByMode(
  plans: readonly NarrationPlan[],
  modeOrder?: readonly string[],
): PlanModeGroup[] {
  const orderIndex = new Map((modeOrder ?? []).map((mode, index) => [mode, index]));
  const firstSeen = new Map<string, number>();
  const groups = new Map<string, NarrationPlan[]>();
  plans.forEach((plan, index) => {
    if (!firstSeen.has(plan.narration_mode)) firstSeen.set(plan.narration_mode, index);
    const list = groups.get(plan.narration_mode) ?? [];
    list.push(plan);
    groups.set(plan.narration_mode, list);
  });
  return [...groups.entries()]
    .sort(([a], [b]) => {
      const oa = orderIndex.get(a);
      const ob = orderIndex.get(b);
      if (oa !== undefined && ob !== undefined && oa !== ob) return oa - ob;
      if (oa !== undefined && ob === undefined) return -1;
      if (oa === undefined && ob !== undefined) return 1;
      return (firstSeen.get(a) ?? 0) - (firstSeen.get(b) ?? 0);
    })
    .map(([mode, list]) => ({
      mode,
      plans: list,
      selectableIds: list.filter((plan) => planCardView(plan).pickable).map((plan) => plan.id),
      issueCount: list.filter((plan) => copyVerdict(plan) === 'issue').length,
    }));
}

